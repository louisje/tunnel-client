"""Reference durable key generation; caller independently pins latest state."""
import struct
from contextlib import closing
import external_artifact_authority as ea
from source_provenance import canonical

def verify(helper,key,raw,sig,kind):
    if type(key) is not bytes or len(key)!=32 or key==bytes(32) or type(sig) is not bytes or len(sig)!=64:
        raise ValueError("invalid authority signature input")
    frame=b"".join(struct.pack(">I",len(x))+x for x in (key,raw,sig))
    r=ea.ip.execute_helper(helper,frame,("--verify-"+kind,))
    if r.returncode or r.stdout!=("authority-"+kind+"-v1").encode():
        raise ValueError("authority signature rejected")

def rotation_bytes(registry_id,generation,old,new):
    if not ea.ip.valid_pin(registry_id) or type(generation) is not int or generation<0 or old==new or any(type(k) is not bytes or len(k)!=32 or k==bytes(32) for k in (old,new)):
        raise ValueError("invalid rotation")
    return canonical(dict(schemaVersion=1,registryID=registry_id,generation=generation,oldKey=old.hex(),newKey=new.hex()))

class KeyGeneration:
    def __init__(self,store,helper_path,helper_pin):
        self.store=store
        self.helper=ea.ip.helper_snapshot(helper_path,helper_pin)

    def initialize(self,key):
        if type(key) is not bytes or len(key)!=32 or key==bytes(32):
            raise ValueError("invalid initial key")
        with closing(self.store.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE authority_keys (singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL, public_key BLOB NOT NULL)")
            db.execute("CREATE TABLE authority_key_history (public_key BLOB PRIMARY KEY)")
            db.execute("INSERT INTO authority_key_history VALUES (?)",(key,))
            db.execute("INSERT INTO authority_keys VALUES (1,0,?)",(key,))
            db.execute("COMMIT")

    def rotate(self,generation,old,new,old_sig,new_sig):
        raw=rotation_bytes(self.store.registry_id,generation,old,new)
        verify(self.helper,old,raw,old_sig,"rotation")
        verify(self.helper,new,raw,new_sig,"rotation")
        with closing(self.store.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            cur=db.execute("UPDATE authority_keys SET generation=generation+1,public_key=? WHERE singleton=1 AND generation=? AND public_key=? AND EXISTS (SELECT 1 FROM state WHERE id=? AND retired=0)",(new,generation,old,self.store.registry_id))
            if cur.rowcount!=1: raise ValueError("rotation CAS rejected")
            if db.execute("SELECT 1 FROM authority_key_history WHERE public_key=?",(new,)).fetchone():
                raise ValueError("retired authority key reuse rejected")
            db.execute("INSERT INTO authority_key_history VALUES (?)",(new,))
            db.execute("COMMIT")
