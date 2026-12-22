import subprocess,sys
from pathlib import Path
from workspace_accounting import HardWorkspace,Budget
from unified_executor import bounded_mounts
def main(d):
    w=HardWorkspace(d/"scratch",Budget(1048576),1048576)
    high=HardWorkspace(d/"high",Budget(1048576),1048576,inodes=131072)
    try:
        # Static audit binary is also the harmless target: exec with no arguments
        # returns 125, so use a static success binary supplied by the fixture.
        a=bounded_mounts(["/usr/bin/bwrap","--unshare-all","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp"],w.root)
        a+=["--ro-bind",str(d/"audit"),"/audit-launcher","--ro-bind",str(d/"ok"),"/closure","--ro-bind",str(d/"ok"),"/lib","--ro-bind",str(d/"ok"),"/policy/go/telemetry/mode"]
        for name,extra,mode,expected in [
          ("missing-policy",[],"historical",125),
          ("historical",[],"historical",0),
          ("missing-dependency",[],"dependency",125),
          ("dependency",["--bind",str(w.root),"/work","--bind",str(w.root),"/deps","--ro-bind",str(d/"ok"),"/tmp/.cache/pnpm"],"dependency",0),
          ("inode",["--bind",str(high.root),"/tmp"],"historical",125),
          ("filesystem",["--bind",str(d),"/tmp"],"historical",125),
          ("unexpected-readonly",["--ro-bind",str(d/"ok"),"/extra"],"historical",125)]:
            base=a[:-3] if name=="missing-policy" else a
            r=subprocess.run(base+extra+["--remount-ro","/","/audit-launcher",mode,"/closure"])
            assert r.returncode==expected,(name,r.returncode,expected)
            print(name,"PASS",flush=True)
    finally:high.close();w.close()
if __name__=="__main__":main(Path(sys.argv[1]))
