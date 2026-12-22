"""Local reference external checkpoint store, not a hardware anti-rollback root."""
import sqlite3
from contextlib import closing
import os
import json
import archive_provenance as ap
import external_artifact_authority as ea
from source_provenance import canonical, unique_object

class CheckpointStore:
    @staticmethod
    def provision(path, registry_id, digest):
        if not all(ea.ip.valid_pin(x) for x in (registry_id,digest)):
            raise ValueError("invalid checkpoint identity")
        p=ea.private_path(path,existing=False)
        os.close(os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600))
        with closing(sqlite3.connect(p,isolation_level=None)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE state (id TEXT PRIMARY KEY, digest TEXT NOT NULL, generation INTEGER NOT NULL, retired INTEGER NOT NULL)")
            db.execute("INSERT INTO state VALUES (?,?,0,0)",(registry_id,digest))
            db.execute("COMMIT")
        fd=os.open(p.parent,os.O_DIRECTORY|os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)

    def __init__(self,path,registry_id,signer,authorize, *, helper_path=None, helper_pin=None,
                 max_receipts=None, max_pages=None):
        self.path=ea.private_path(path)
        self.registry_id=registry_id
        self.signer=signer
        self.authorize=authorize
        self.max_receipts=max_receipts
        self.max_pages=max_pages
        if any(type(n) is not int or n < 1 for n in (max_receipts, max_pages) if n is not None):
            raise ValueError("invalid checkpoint capacity")
        self.helper=ea.ip.helper_snapshot(helper_path,helper_pin) if helper_path is not None else None

    def connect(self):
        ea.private_path(self.path)
        db=sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        if self.max_pages is not None:
            if db.execute("PRAGMA page_size").fetchone()[0] != 4096:
                db.close()
                raise ValueError("unsupported checkpoint page size")
            actual=db.execute("PRAGMA max_page_count="+str(self.max_pages)).fetchone()[0]
            if actual > self.max_pages:
                db.close()
                raise ValueError("checkpoint page capacity exceeded")
        return db

    def require(self,registry_id,digest):
        with closing(self.connect()) as db:
            row=db.execute("SELECT digest,retired FROM state WHERE id=?",(registry_id,)).fetchone()
        if registry_id!=self.registry_id or row!=(digest,0):
            raise ValueError("external checkpoint mismatch or retired")

    def advance(self,receipt, *, generation=None, signature=None):
        return self._advance(receipt,generation=generation,signature=signature,recovery=False)

    def recover(self,receipt, *, generation=None, signature=None):
        return self._advance(receipt,generation=generation,signature=signature,recovery=True)

    def _advance(self,receipt, *, generation, signature, recovery):
        r=json.loads(receipt,object_pairs_hook=unique_object)
        if (set(r)!={"schemaVersion","registryID","challenge","recordSHA256","beforeSHA256","afterSHA256"}
            or type(r["schemaVersion"]) is not int or r["schemaVersion"]!=1
            or r["registryID"]!=self.registry_id or canonical(r)!=receipt
            or not all(ea.ip.valid_pin(r[k]) for k in ("challenge","recordSHA256","beforeSHA256","afterSHA256"))
            or r["beforeSHA256"]==r["afterSHA256"]):
            raise ValueError("invalid checkpoint transition")
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS receipts (payload BLOB PRIMARY KEY, signature BLOB NOT NULL)")
            keyed=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='authority_keys'").fetchone()
            if keyed:
                from authority_key_generation import verify
                current=db.execute("SELECT generation,public_key FROM authority_keys WHERE singleton=1").fetchone()
                if current is None or type(generation) is not int or current[0]!=generation or self.helper is None:
                    raise ValueError("authority generation mismatch")
                payload=canonical(dict(schemaVersion=1,generation=generation,receipt=r))
                verify(self.helper,current[1],payload,signature,"transition")
            if self.authorize(receipt) is not True:
                raise ValueError("external transition unauthorized")
            previous=db.execute("SELECT signature FROM receipts WHERE payload=?",(receipt,)).fetchone()
            if previous:
                if not recovery: raise ValueError("external checkpoint CAS rejected")
                state=db.execute("SELECT digest,retired FROM state WHERE id=?",(self.registry_id,)).fetchone()
                if state!=(r["afterSHA256"],0): raise ValueError("receipt checkpoint no longer current")
                return previous[0]
            if self.max_receipts is not None and db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] >= self.max_receipts:
                raise ValueError("checkpoint receipt capacity exhausted")
            cur=db.execute("UPDATE state SET digest=?,generation=generation+1 WHERE id=? AND digest=? AND retired=0",
                (r["afterSHA256"],self.registry_id,r["beforeSHA256"]))
            if cur.rowcount!=1: raise ValueError("external checkpoint CAS rejected")
            sig=self.signer(receipt)
            if type(sig) is not bytes or len(sig)!=64: raise ValueError("invalid signer output")
            db.execute("INSERT INTO receipts VALUES (?,?)",(receipt,sig))
            db.execute("COMMIT")
            return sig

    def retire(self,digest):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            cur=db.execute("UPDATE state SET retired=1,generation=generation+1 WHERE id=? AND digest=? AND retired=0",(self.registry_id,digest))
            if cur.rowcount!=1: raise ValueError("retirement rejected")
            db.execute("COMMIT")
