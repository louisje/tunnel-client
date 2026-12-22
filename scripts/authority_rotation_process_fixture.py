"""Actual independent processes race the same signed rotation."""
import sys
import subprocess
import tempfile
from pathlib import Path
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration,rotation_bytes
from archive_provenance import digest

def worker(args):
    db,rid,helper,pin,old,new,a,b=args
    s=CheckpointStore(Path(db),rid,None,None)
    k=KeyGeneration(s,Path(helper),pin)
    print("READY",flush=True)
    if sys.stdin.readline()!="go\n":raise RuntimeError("barrier")
    try:
        k.rotate(0,bytes.fromhex(old),bytes.fromhex(new),bytes.fromhex(a),bytes.fromhex(b))
    except ValueError as exc:
        if "CAS" not in str(exc):raise
        print("REJECT",flush=True)
        return 2
    print("ACCEPT",flush=True)
    return 0

def main():
    e=Path(Path('/tmp/tunnel-l65c-final.latest').read_text().strip())
    helper=e/'helper';pin=(e/'helper-pin').read_text().strip();signer=e/'signer'
    old,new=[subprocess.check_output([str(signer),x,'public']) for x in ('root','next')]
    with tempfile.TemporaryDirectory() as d:
        p=Path(d);db=p/'external';rid=digest(b'process registry');initial=digest(b'initial')
        CheckpointStore.provision(db,rid,initial)
        k=KeyGeneration(CheckpointStore(db,rid,None,None),helper,pin);k.initialize(old)
        f=p/'rotation';f.write_bytes(rotation_bytes(rid,0,old,new))
        a,b=[subprocess.check_output([str(signer),x,str(f),'rotation']) for x in ('root','next')]
        cmd=[sys.executable,'-B',__file__,'worker',str(db),rid,str(helper),pin,old.hex(),new.hex(),a.hex(),b.hex()]
        workers=[]
        try:
            for _ in range(2):
                w=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True);workers.append(w)
            for w in workers:assert w.stdout.readline()=='READY\n'
            results=[w.communicate('go\n') for w in workers]
            assert sorted(w.returncode for w in workers)==[0,2],results
            print('PASS independent process rotation CAS',results)
            r=subprocess.run(cmd,input='go\n',text=True,capture_output=True)
            assert r.returncode==2,r
            print('PASS fresh process stale rotation rejection')
        finally:
            for w in workers:
                if w.poll() is None:w.kill();w.wait()
if __name__=='__main__':
    sys.exit(worker(sys.argv[2:]) if len(sys.argv)>1 else main())
