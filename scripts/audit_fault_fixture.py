import subprocess,sys
from pathlib import Path
from workspace_accounting import HardWorkspace,Budget
from unified_executor import bounded_mounts
def main(d):
    w=HardWorkspace(d/"fault-scratch",Budget(1048576),1048576)
    large=HardWorkspace(d/"large-scratch",Budget(536870912),536870912)
    try:
        a=bounded_mounts(["/usr/bin/bwrap","--unshare-all","--cap-drop","ALL","--ro-bind","/usr","/usr","--ro-bind","/lib","/lib","--proc","/proc","--dev","/dev","--tmpfs","/tmp"],w.root)
        a+=["--ro-bind",str(d/"audit"),"/audit"]
        for name,extra,expected in [
            ("valid",[],0),
            ("unexpected",["--tmpfs","/unexpected"],125),
            ("capacity",["--bind",str(large.root),"/tmp"],125),
            ("device",["--dev-bind","/dev/zero","/dev/null"],125)]:
            r=subprocess.run(a+extra+["--remount-ro","/","/audit","/usr/bin/true"])
            assert r.returncode==expected,(name,r.returncode,expected)
            print(name,"PASS",flush=True)
    finally:large.close();w.close()
if __name__=="__main__":main(Path(sys.argv[1]))
