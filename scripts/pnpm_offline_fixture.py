"""Actual admin UI frozen offline install in a disposable isolated store."""
import sys,json,hashlib,tempfile,shutil,sqlite3
from pathlib import Path
from unittest.mock import patch
import unified_executor as ue

def exercise(scope):
    m,s,b,d=(scope[k] for k in ("m","s","b","d"))
    source=d/"source";source.mkdir()
    for name in ("package.json","pnpm-lock.yaml"):shutil.copy2(Path("adminui")/name,source/name)
    pins={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    store=d/"store";shutil.copytree("/tmp/tunnel-client-adminui-pnpm-store",store,ignore=shutil.ignore_patterns("index.db-shm","index.db-wal"))
    shutil.copytree(Path.home()/".cache/pnpm",d/"metadata")
    token=m.install(s);original=ue._command
    results={}
    def run(name,cache):
        work=d/name;shutil.copytree(source,work)
        target=Path(tempfile.mkdtemp(dir=d))
        def command(target,k,v):
            args=original(target,k,v);i=args.index("/closure/ui/bin/node")
            return args[:i-2]+["--ro-bind",str(source),"/source","--bind",str(cache),"/deps","--bind",str(work),"/work","--ro-bind",str(d/"metadata"),"/tmp/.cache/pnpm","--remount-ro","/","--chdir","/work","/closure/ui/bin/node","/closure/ui/cache/v1/pnpm/12.14.0/bin/pnpm.mjs","--pm-on-fail=ignore","install","--offline","--frozen-lockfile","--ignore-scripts","--store-dir","/deps","--package-import-method=copy"]
        try:
            with patch.object(ue,"_command",command):
                try:out=ue._run(m._manager,token,m._digest,target,"node","12.14.0")
                except RuntimeError as e:results[name]=str(e)
                else:results[name]=out.decode()
        finally:target.rmdir()
        assert all(hashlib.sha256((work/k).read_bytes()).hexdigest()==v for k,v in pins.items())
        print(name,results[name][:1500],flush=True)
    try:
        run("positive",store)
        empty=d/"empty";empty.mkdir();run("missing",empty)
    finally:m.close();m.reap()
    assert b.used==0
    (d/"results.json").write_text(json.dumps(results,indent=2))
if __name__=="__main__":
    check=Path(sys.argv[1]);sys.argv=sys.argv[1:];scope={}
    exec(compile(check.read_text().split("token=m.install(s)")[0],str(check),"exec"),scope)
    exercise(scope)
