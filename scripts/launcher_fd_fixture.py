import sys,os,hashlib,subprocess
from pathlib import Path
from trusted_launcher import seal
from unified_executor import bounded_mounts,audit_command
from isolated_build import filtered_command
from workspace_accounting import HardWorkspace,Budget
d=Path(sys.argv[1]);data=(d/"audit").read_bytes();digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
w=HardWorkspace(d/"fd-scratch",Budget(1048576),1048576)
try:
 a=bounded_mounts(["/usr/bin/bwrap","--unshare-all","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp"],w.root)
 a+=["--ro-bind",str(d/"ok"),"/closure","--ro-bind",str(d/"ok"),"/lib","--ro-bind",str(d/"ok"),"/policy/go/telemetry/mode","--remount-ro","/","/closure"]
 with filtered_command(audit_command(a,"/closure",fd=fd,digest=digest)) as (cmd,fds):
  subprocess.run(cmd,pass_fds=tuple(fds)+(fd,),check=True)
 print("SEALED FD RO-BIND-DATA SECCOMP PASS")
finally:w.close();os.close(fd)
