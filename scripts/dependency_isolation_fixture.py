"""Offline missing-cache and filesystem/network boundary probes; no real install."""
import json,sys,subprocess
from pathlib import Path
from unittest.mock import patch
import unified_executor as ue

def exercise(scope):
    m,s,b,d=(scope[k] for k in ("m","s","b","d"))
    token=m.install(s); original=ue._command
    results={}
    def probe(name,kind,tail,expected):
        def command(target,k,v):
            args=original(target,k,v)
            binary="/closure/go/bin/go" if k=="go" else "/closure/ui/bin/node"
            return args[:args.index(binary)]+["--setenv","GOPROXY","off","--setenv","GOSUMDB","off","--setenv","GOMODCACHE","/tmp/modules"]+tail
        with patch.object(ue,"_command",command):
            # Fixed test-only command; use real owner, mount, seccomp and process lifecycle.
            import tempfile
            target=Path(tempfile.mkdtemp(dir=d))
            try:
                try:out=ue._run(m._manager,token,m._digest,target,kind,"12.14.0")
                except RuntimeError as e:
                    assert expected in str(e),str(e);results[name]=str(e)
                else:
                    assert expected in out.decode(),repr(out);results[name]=out.decode()
            finally:target.rmdir()
    try:
        js="""const fs=require('fs'),net=require('net');try{fs.writeFileSync('/closure/ui/project/package.json','x');throw Error('write allowed')}catch(e){if(e.code!=='EROFS')throw e}if(fs.existsSync('/home/louis'))throw Error('host visible');const c=net.connect(443,'192.0.2.1');c.on('error',e=>{if(!['ENETUNREACH','EHOSTUNREACH','EPERM'].includes(e.code))throw e;console.log('BOUNDARY_OK '+e.code)});"""
        probe("boundary","node",["/closure/ui/bin/node","-e",js],"BOUNDARY_OK")
        probe("go_missing","go",["/closure/go/bin/go","mod","download","example.invalid/missing@v1.0.0"],"module lookup disabled by GOPROXY=off")
        prefix="/closure/ui/cache/v1/pnpm/12.14.0/pnpm-native"
        probe("pnpm_readonly_lockfile","node",[prefix,"--pm-on-fail=ignore","fetch","--offline","--store-dir","/tmp/empty-store","--dir","/closure/ui/project"],"ERR_PNPM_LOCKFILE_WRITE_FILE")
    finally:m.close();m.reap()
    assert b.used==0
    (d/"dependency-results.json").write_text(json.dumps(results,indent=2))
    print(results,flush=True)
if __name__=="__main__":
    check=Path(sys.argv[1]);sys.argv=sys.argv[1:];scope={}
    exec(compile(check.read_text().split("token=m.install(s)")[0],str(check),"exec"),scope)
    exercise(scope)
