"""Synthetic offline dependency fixtures with actual sealed tools."""
import sys,json,hashlib,tempfile,os,shutil
from pathlib import Path
from unittest.mock import patch
import unified_executor as ue
from dependency_staging import stage,NAMES,verify

def exercise(scope):
    m,s,b,d=(scope[k] for k in ("m","s","b","d"))
    source=d/"source";source.mkdir()
    files={"go.mod":"module example.invalid/test\n\ngo 1.27\n","go.sum":"","package.json":'{"name":"fixture","version":"1.0.0","private":true}',"pnpm-lock.yaml":"lockfileVersion: '9.0'\n\nimporters:\n  .: {}\n"}
    if os.environ.get("FIXTURE_MODULE_CACHE"):
        files["go.mod"]+="\nrequire github.com/google/uuid v1.6.0\n"
        files["go.sum"]="".join(line+"\n" for line in Path("go.sum").read_text().splitlines() if line.startswith("github.com/google/uuid v1.6.0"))
        assert len(files["go.sum"].splitlines())==2
    for k,v in files.items():(source/k).write_text(v)
    pins={k:hashlib.sha256((source/k).read_bytes()).hexdigest() for k in NAMES}
    work=d/"workspace";stage(source,work,pins)
    cache=d/"cache";cache.mkdir()
    if os.environ.get("FIXTURE_MODULE_CACHE"):
        host=Path(os.environ["FIXTURE_MODULE_CACHE"])
        for rel in ("github.com/google/uuid@v1.6.0","cache/download/github.com/google/uuid/@v"):
            shutil.copytree(host/rel,cache/rel)
        from dependency_provenance import verify_modules
        sums={line.split()[1]:line.split()[2] for line in files["go.sum"].splitlines()}
        verify_modules({"github.com/google/uuid@v1.6.0":{"Path":"github.com/google/uuid","Version":"v1.6.0","Sum":sums["v1.6.0"],"GoModSum":sums["v1.6.0/go.mod"]}},cache)
    token=m.install(s);original=ue._command
    results={}
    def run(name,kind,tail,expected=None):
        def command(target,k,v):
            args=original(target,k,v);binary="/closure/go/bin/go" if k=="go" else "/closure/ui/bin/node"
            return args[:args.index(binary)-2]+["--ro-bind",str(source),"/source","--ro-bind",str(cache),"/deps","--bind",str(work),"/work","--setenv","GOPROXY","off","--setenv","GOSUMDB","off","--setenv","GOMODCACHE","/deps","--setenv","GOCACHE","/tmp/gocache","--remount-ro","/","--chdir","/work"]+tail
        target=Path(tempfile.mkdtemp(dir=d))
        try:
            with patch.object(ue,"_command",command):
                try:out=ue._run(m._manager,token,m._digest,target,kind,"12.14.0")
                except RuntimeError as e:
                    if expected is None or expected not in str(e):raise
                    results[name]=str(e)
                else:
                    assert expected is None;results[name]=out.decode()
        finally:target.rmdir()
    try:
        run("go_positive","go",["/closure/go/bin/go","list","-m"])
        if os.environ.get("FIXTURE_MODULE_CACHE"):
            run("go_cached","go",["/closure/go/bin/go","mod","download","github.com/google/uuid@v1.6.0"])
        run("go_missing","go",["/closure/go/bin/go","mod","download","example.invalid/missing@v1.0.0"],"module lookup disabled")
        prefix="/closure/ui/cache/v1/pnpm/12.14.0/pnpm-native"
        run("pnpm_positive","node",[prefix,"--pm-on-fail=ignore","install","--offline","--frozen-lockfile","--ignore-scripts","--store-dir","/tmp/store"])
        run("boundary","node",["/closure/ui/bin/node","-e","const f=require('fs');for(const p of ['/source/x','/deps/x','/work/../escape']){try{f.writeFileSync(p,'x');throw Error('escape '+p)}catch(e){if(!['EROFS','EACCES'].includes(e.code))throw e;console.log(p+' '+e.code)}}if(f.existsSync('/home/louis'))throw Error('host fallback');f.writeFileSync('/work/ok','ok');console.log('OK')"])
        verify(source,pins);verify(work,pins)
    finally:m.close();m.reap()
    assert b.used==0
    (d/"results.json").write_text(json.dumps(results,indent=2));print(results)
if __name__=="__main__":
    check=Path(sys.argv[1]);sys.argv=sys.argv[1:];scope={}
    exec(compile(check.read_text().split("token=m.install(s)")[0],str(check),"exec"),scope)
    exercise(scope)
