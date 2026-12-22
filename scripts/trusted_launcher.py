"""Immutable launcher transport; digest must come from trusted configuration."""
import os,stat,fcntl,hashlib
from pathlib import Path
SEALS=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL
def verify(fd,digest):
    if fcntl.fcntl(fd,fcntl.F_GET_SEALS)&SEALS!=SEALS:
        raise ValueError("launcher not sealed")
    data=os.pread(fd,8*1024*1024+1,0)
    if len(data)>8*1024*1024 or hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError("launcher digest mismatch")
def seal(data,digest):
    fd=os.memfd_create("tunnel-audit",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    try:
        with os.fdopen(os.dup(fd),"wb") as out:out.write(data)
        os.fchmod(fd,0o555)
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,SEALS)
        verify(fd,digest)
        return fd
    except BaseException:os.close(fd);raise
def admit(digest):
    return _admit_at("/",("usr","local","libexec","tunnel-mount-audit"),digest)

def _admit_at(root_path,parts,digest):
    fd=os.open(root_path,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        root=os.fstat(fd)
        if root.st_uid!=0 or root.st_mode&0o022:raise ValueError("untrusted root ownership")
        for i,part in enumerate(parts):
            last=i==len(parts)-1
            child=os.open(part,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK|(0 if last else os.O_DIRECTORY),dir_fd=fd)
            os.close(fd);fd=child
            st=os.fstat(fd)
            if st.st_uid!=0 or st.st_mode&0o022:raise ValueError("untrusted launcher ownership")
        if not stat.S_ISREG(st.st_mode) or not st.st_mode&0o111:raise ValueError("launcher type")
        return seal(os.pread(fd,8*1024*1024+1,0),digest)
    finally:os.close(fd)


def launch(argv,policy_path,authority_digest):
    """Host-side entry: validate authority and installed launcher before unshare."""
    import subprocess
    from executor_authority import load_policy
    policy=load_policy(policy_path,authority_digest)
    digest=policy.get("launcher_sha256")
    if digest is None:raise ValueError("launcher authority required")
    fd=admit(digest)
    try:
        return subprocess.run(["unshare","-Urnm",*argv,str(fd)],pass_fds=(fd,),check=True)
    finally:os.close(fd)
