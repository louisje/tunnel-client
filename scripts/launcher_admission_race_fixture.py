import os,sys,hashlib,threading
from pathlib import Path
from unittest.mock import patch
from trusted_launcher import _admit_at,verify
root=Path(sys.argv[1]);root.mkdir(mode=0o700)
p=root/"launcher";p.write_bytes(b"trusted");p.chmod(0o555)
digest=hashlib.sha256(b"trusted").hexdigest()
opened=threading.Event();replaced=threading.Event()
real=os.open
def hook(path,*args,**kw):
    fd=real(path,*args,**kw)
    if path=="launcher":
        opened.set()
        if not replaced.wait(2):os.close(fd);raise RuntimeError("replacement barrier")
    return fd
def replace():
    if not opened.wait(2):return
    q=root/"new";q.write_bytes(b"untrusted");q.chmod(0o555);q.replace(p);replaced.set()
t=threading.Thread(target=replace);t.start()
with patch("trusted_launcher.os.open",hook):fd=_admit_at(root,("launcher",),digest)
t.join()
try:verify(fd,digest);assert os.pread(fd,7,0)==b"trusted"
finally:os.close(fd)
try:_admit_at(root,("launcher",),digest)
except ValueError:print("ADMISSION REPLACEMENT RACE PASS")
else:raise AssertionError("replacement admitted")
