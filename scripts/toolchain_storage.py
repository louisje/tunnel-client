"""Unified storage planning and reservation primitives; no production integration."""
import hashlib,re,threading
from pathlib import PurePosixPath
from source_provenance import canonical

def plan(groups,limits,global_limit):
    if set(groups)!=set(limits) or type(global_limit)!=int or global_limit<=0:raise ValueError("budget schema")
    blobs={};views={}
    for name,entries in sorted(groups.items()):
        if not re.fullmatch(r"[a-z][a-z0-9-]*",name) or type(limits[name])!=int or limits[name]<=0:raise ValueError("group policy")
        files={};total=0
        for path,r in sorted(entries.items()):
            p=PurePosixPath(path)
            if not path or p.is_absolute() or p.as_posix()!=path or any(x in (".","..",".git") for x in p.parts) or "\\" in path:raise ValueError("path")
            if set(r)!={"sha256","size","executable"} or not re.fullmatch(r"[0-9a-f]{64}",r["sha256"]) or type(r["size"])!=int or r["size"]<0 or type(r["executable"])!=bool:raise ValueError("file schema")
            h=r["sha256"];n=r["size"]
            if h in blobs and blobs[h]!=n:raise ValueError("digest size conflict")
            blobs[h]=n;total+=n;files[path]=dict(r)
        if any(str(parent) in files for path in files for parent in PurePosixPath(path).parents):raise ValueError("file ancestor")
        if total>limits[name]:raise ValueError("group budget")
        views[name]={"files":files,"logicalBytes":total,"limit":limits[name]}
    unique=sum(blobs.values())
    result={"schemaVersion":1,"views":views,"blobs":blobs,"uniqueBytes":unique,"globalLimit":global_limit}
    if unique+len(canonical(result))>global_limit:raise ValueError("global budget")
    return result

class CloseNotAttempted(OSError):
    """Explicit pre-syscall failure; descriptor ownership remains intact."""

class Budget:
    def __init__(self,limit):
        if type(limit)!=int or limit<=0:raise ValueError("limit")
        self.limit=limit;self.used=0;self.lock=threading.Lock();self._entries={};self._serial=0;self._cleanup={}
    def reserve(self,size):
        if type(size)!=int or size<=0:raise ValueError("size")
        with self.lock:
            if size>self.limit-self.used:raise ValueError("capacity")
            self._serial+=1
            lease=Lease(self,size,self._serial)
            self._entries[lease._id]=(size,None,"RESERVED")
            self.used+=size
            return lease
    def retain_cleanup(self,store):
        with self.lock:self._cleanup[store._lease._id]=store
    def reap_cleanup(self):
        with self.lock:pending=list(self._cleanup.items())
        for identity,store in pending:
            try:store._close(True)
            except CloseNotAttempted:continue
            except OSError:pass
            with self.lock:self._cleanup.pop(identity,None)
    def snapshot(self):
        with self.lock:
            entries=[dict(id=k,size=v[0],generation=v[1],state=v[2]) for k,v in sorted(self._entries.items())]
            return dict(limit=self.limit,used=self.used,available=self.limit-self.used,entries=entries,pendingCleanup=len(self._cleanup),
                        states={state:sum(e["size"] for e in entries if e["state"]==state) for state in ("RESERVED","ACTIVE","RETIRED","QUARANTINED")})

class Lease:
    def __init__(self,budget,size,identity):self._budget=budget;self._size=size;self._id=identity;self._closed=False
    def close(self):
        with self._budget.lock:
            if not self._closed:
                del self._budget._entries[self._id]
                self._budget._cleanup.pop(self._id,None)
                self._budget.used-=self._size;self._closed=True
    def classify(self,generation,state):
        with self._budget.lock:
            if self._closed:raise ValueError("closed lease")
            size,old,prior=self._budget._entries[self._id]
            if old is not None and old!=generation:raise ValueError("generation ownership")
            allowed={"RESERVED":{"ACTIVE","QUARANTINED"},"ACTIVE":{"RETIRED","QUARANTINED"},"RETIRED":{"QUARANTINED"},"QUARANTINED":{"RETIRED"}}
            if state!=prior and state not in allowed[prior]:raise ValueError("accounting transition")
            self._budget._entries[self._id]=(size,generation,state)
    def transfer(self):
        with self._budget.lock:
            if self._closed:raise ValueError("closed lease")
            other=Lease(self._budget,self._size,self._id);self._closed=True
            return other
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

class SealedStore:
    """Single owner prototype. Charge full serialized memfd until close."""
    def __init__(self,groups,roots,limits,budget,origins,expected_dirs=None):
        import os,fcntl,stat
        from pathlib import Path
        if set(groups)!=set(roots) or set(groups)!=set(origins):raise ValueError("origin set")
        manifest=plan(groups,limits,budget.limit)
        manifest["origins"]={k:hashlib.sha256(v).hexdigest() for k,v in origins.items()}
        topology={}
        for name,root in roots.items():
            root=Path(root).resolve(strict=True);dirs=[];files=[]
            for parent,ds,fs in os.walk(root,onerror=lambda e: (_ for _ in ()).throw(e)):
                for x in ds+fs:
                    p=Path(parent)/x;st=p.lstat();rel=p.relative_to(root).as_posix()
                    if stat.S_ISDIR(st.st_mode):dirs.append(rel)
                    elif stat.S_ISREG(st.st_mode) and st.st_nlink==1:files.append(rel)
                    else:raise ValueError("unsupported entry")
            if set(files)!=set(groups[name]):raise ValueError("file set")
            topology[name]=sorted(dirs)
        if expected_dirs is not None and topology!=expected_dirs:raise ValueError("directory topology")
        manifest["directories"]=topology
        offsets={};pos=0
        for h,n in sorted(manifest["blobs"].items()):offsets[h]=pos;pos+=n
        manifest["offsets"]=offsets
        raw=canonical(manifest)
        self._lock=threading.Lock();self._fd=None;self._claimed=False
        self._lease=budget.reserve(pos+len(raw))
        try:
            self._fd=os.memfd_create("toolchain-blobs",os.MFD_ALLOW_SEALING|os.MFD_CLOEXEC)
            written=set()
            for name,entries in groups.items():
                for path,r in entries.items():
                    p=Path(roots[name])/path;h=r["sha256"];size=r["size"]
                    with open_beneath(roots[name],path) as f:
                        before=os.fstat(f.fileno());digest=hashlib.sha256();n=0
                        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size!=size or bool(before.st_mode&0o100)!=r["executable"]:raise ValueError("input metadata")
                        while True:
                            chunk=f.read(1024*1024)
                            if not chunk:break
                            digest.update(chunk)
                            if n+len(chunk)>size:raise ValueError("input growth")
                            if h not in written and os.pwrite(self._fd,chunk,offsets[h]+n)!=len(chunk):raise OSError("short write")
                            n+=len(chunk)
                        after=os.fstat(f.fileno())
                        if (before.st_ino,before.st_dev,before.st_ctime_ns,before.st_mtime_ns,before.st_size)!=(after.st_ino,after.st_dev,after.st_ctime_ns,after.st_mtime_ns,after.st_size) or n!=size or digest.hexdigest()!=h:raise ValueError("input digest")
                    written.add(h)
            if os.pwrite(self._fd,raw,pos)!=len(raw):raise OSError("metadata write")
            fcntl.fcntl(self._fd,fcntl.F_ADD_SEALS,15)
            self._metadata=raw;self.size=pos+len(raw);self._lease=self._lease.transfer()
        except BaseException as original:
            try:self.close()
            except OSError as cleanup:
                if self._fd is not None:budget.retain_cleanup(self)
                original.add_note("constructor cleanup retained")
                raise original from cleanup
            raise
    def _account(self,generation,state):
        self._lease.classify(generation,state)
    def _claim(self):
        with self._lock:
            if self._claimed or self._fd is None:raise ValueError("store ownership")
            self._claimed=True
    def close(self):
        self._close(False)
    def _close_owned(self):
        self._close(True)
    def _close(self,owned):
        import os
        with self._lock:
            if self._claimed and not owned:raise ValueError("owned store")
            if self._fd is not None:
                fd=self._fd
                # Linux close consumes the descriptor even on EINTR/EIO; never retry its number.
                self._fd=None
                try:os.close(fd)
                except OSError as exc:
                    if isinstance(exc,CloseNotAttempted):
                        # Explicit pre-syscall fault injection only.
                        self._fd=fd
                        with self._lease._budget.lock:
                            _,generation,_=self._lease._budget._entries[self._lease._id]
                        self._lease.classify(generation,"QUARANTINED")
                        raise
                    self._lease.close()
                    raise
            self._lease.close()
    @property
    def metadata(self):return self._metadata
    def read(self,view,path,offset=0,count=131072):
        import os,json
        with self._lock:
            if self._fd is None:raise ValueError("closed")
            m=json.loads(self.metadata);r=m["views"][view]["files"][path]
            if type(offset)!=int or type(count)!=int or offset<0 or not 0<=count<=131072:raise ValueError("read bounds")
            return os.pread(self._fd,min(count,max(0,r["size"]-offset)),m["offsets"][r["sha256"]]+min(offset,r["size"]))


def open_beneath(root,path):
    import os
    from pathlib import Path
    parts=Path(root).absolute().parts[1:]+PurePosixPath(path).parts
    fd=os.open("/",os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in parts[:-1]:
            if part in ("..","."):raise ValueError("path component")
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            os.close(fd);fd=child
        return os.fdopen(os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd),"rb")
    finally:os.close(fd)

def bind_origins(groups,origins):
    import json
    for name,raw in origins.items():
        v=json.loads(raw)
        if canonical(v)!=raw:raise ValueError("origin canonical")
        if name=="go":
            projected={k:{"sha256":e["sha256"],"size":e["size"],"executable":bool(e["mode"]&0o100)} for k,e in v["files"].items() if "size" in e}
            if projected!=groups[name]:raise ValueError("go projection")
        elif name=="ui":
            if v!={k:{"sha256":e["sha256"],"executable":e["executable"]} for k,e in groups[name].items()}:raise ValueError("ui projection")
        else:raise ValueError("origin kind")

from sealed_fuse import Snapshot
class StoreFuse(Snapshot):
    """Borrowed descriptor; owner must outlive mounted context."""
    def __init__(self,store):
        import json
        from types import MappingProxyType
        self.fd=store._fd
        m=json.loads(store.metadata);nodes=[("",True,0,0,0o40555)]
        for name,v in m["views"].items():
            nodes.append((name,True,0,0,0o40555))
            nodes.extend((name+"/"+p,True,0,0,0o40555) for p in m["directories"][name])
            nodes.extend((name+"/"+p,False,m["offsets"][r["sha256"]],r["size"],0o100555 if r["executable"] else 0o100444) for p,r in v["files"].items())
        self.nodes=tuple(sorted(nodes));self.ids=MappingProxyType({n[0]:i for i,n in enumerate(self.nodes,1)})
        children={p:[] for p,d,*_ in self.nodes if d}
        for i,(p,d,*_) in enumerate(self.nodes,1):
            if p:children[p.rpartition("/")[0]].append((p.rpartition("/")[2],i,d))
        self.children=MappingProxyType({k:tuple(v) for k,v in children.items()})
    def close(self):raise ValueError("borrowed descriptor")
