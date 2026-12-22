import os,sys,hashlib,subprocess,select,time
from pathlib import Path
from trusted_launcher import seal
from unified_executor import bounded_mounts,audit_command
from isolated_build import filtered_command
from workspace_accounting import HardWorkspace,Budget
d=Path(sys.argv[1]);data=(d/"audit").read_bytes();digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
w=HardWorkspace(d/"scratch",Budget(1048576),1048576)
try:
 a=bounded_mounts(["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp"],w.root)
 a+=["--ro-bind",str(d/"descendant"),"/closure","--ro-bind",str(d/"descendant"),"/lib","--ro-bind",str(d/"descendant"),"/policy/go/telemetry/mode","--remount-ro","/","/closure"]
 with filtered_command(audit_command(a,"/closure",fd=fd,digest=digest)) as (cmd,fds):
  p=subprocess.Popen(cmd,pass_fds=tuple(fds)+(fd,),stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,bufsize=0)
  try:
   ready=[]
   while len(ready)<2:
    assert select.select([p.stdout],[],[],3)[0]
    ready.append(p.stdout.readline())
   assert b"DESCENDANT READY\n" in ready and b"LEADER READY\n" in ready
   members=[]
   for entry in Path("/proc").iterdir():
    if not entry.name.isdecimal():continue
    try:
     fields=(entry/"stat").read_text().rsplit(")",1)[1].split()
     if int(fields[3])!=p.pid:continue
     print("PROC",entry.name,fields[:5],os.readlink(entry/"exe"),flush=True)
     actual=os.stat(entry/"exe");expected=(d/"descendant").stat()
     if (actual.st_dev,actual.st_ino)!=(expected.st_dev,expected.st_ino):continue
     handle=os.pidfd_open(int(entry.name))
     after=(entry/"stat").read_text().rsplit(")",1)[1].split()
     if after[19]!=fields[19]:os.close(handle);continue
     members.append((int(entry.name),int(fields[1]),handle))
    except (OSError,ValueError,IndexError):continue
   assert len(members)==2,members
   assert any(parent==pid for pid,_,_ in members for _,parent,_ in members)
   print("PIDFD ACTIVE",[(pid,parent) for pid,parent,_ in members],flush=True)
   for pid,parent,handle in members:
    poll=select.poll();poll.register(handle,select.POLLIN);assert not poll.poll(0),pid
   (w.root/"release").touch()
   out,err=p.communicate(timeout=3)
   for pid,parent,handle in members:
    try:
     poll=select.poll();poll.register(handle,select.POLLIN);assert poll.poll(1000),pid
     assert not Path("/proc") .joinpath(str(pid)).exists(),pid
    finally:os.close(handle)
   print("PIDFD EXIT PROVEN",flush=True)
   print(p.returncode,out,err,flush=True)
   assert p.returncode==0
  finally:
   if p.poll() is None:
    os.killpg(p.pid,9);p.wait()
finally:w.close();os.close(fd)
