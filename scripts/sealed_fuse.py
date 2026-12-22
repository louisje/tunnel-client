"""Native Linux FUSE read-only snapshot prototype, not a hardened daemon."""
import os
import fcntl
import errno
import stat
import struct as S
import json
import hashlib
from pathlib import Path
from source_provenance import canonical, verify_manifest

class Snapshot:
    def __init__(self, root, manifest, max_bytes=64*1024*1024, max_entries=10000):
        expected=json.loads(manifest)
        verify_manifest(manifest,expected)
        if not isinstance(expected,dict):raise ValueError("manifest type")
        root=Path(root).resolve(strict=True)
        self.fd=os.memfd_create("source-snapshot",os.MFD_ALLOW_SEALING)
        try:
            nodes=[["",True,0,0,0o40555]]
            total=0
            actual={}
            for parent,dirs,files in os.walk(root,followlinks=False):
                for name in sorted(dirs+files):
                    p=Path(parent)/name;rel=p.relative_to(root).as_posix()
                    if any(x in ('','.','..','.git') for x in rel.split('/')) or '\\' in rel:raise ValueError('invalid path')
                    st=p.lstat()
                    if len(nodes)>=max_entries or p.resolve()!=p or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                        raise ValueError("unsupported snapshot entry")
                    if stat.S_ISDIR(st.st_mode):
                        nodes.append([rel,True,0,0,0o40555]);continue
                    if st.st_nlink!=1 or st.st_size>max_bytes-total:raise ValueError("snapshot limit or link")
                    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),"rb") as f:
                        before=os.fstat(f.fileno())
                        data=f.read(max_bytes-total+1)
                        after=os.fstat(f.fileno())
                    def identity(x):return (x.st_dev,x.st_ino,x.st_mode,x.st_nlink,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
                    if identity(st)!=identity(before) or identity(before)!=identity(after):raise ValueError('input changed')
                    actual[rel]={'sha256':hashlib.sha256(data).hexdigest(),'executable':bool(st.st_mode&0o100)}
                    if len(data)!=st.st_size:raise ValueError("size changed")
                    if os.write(self.fd,data)!=len(data):raise OSError("short write")
                    nodes.append([rel,False,total,len(data),0o100555 if st.st_mode&0o100 else 0o100444]);total+=len(data)
            if actual!=expected:raise ValueError('manifest mismatch')
            nodes.sort(key=lambda n:os.fsencode(n[0]))
            raw=json.dumps(nodes,ensure_ascii=True,separators=(",",":")).encode()
            if len(raw)+total>max_bytes:raise ValueError("metadata limit")
            if os.write(self.fd,raw)!=len(raw):raise OSError("short metadata write")
            fcntl.fcntl(self.fd,fcntl.F_ADD_SEALS,15)
            self.nodes=json.loads(os.pread(self.fd,len(raw),total))
            self.ids={n[0]:i for i,n in enumerate(self.nodes,1)}
            self.children={p:[] for p,d,*_ in self.nodes if d}
            for i,(p,d,*_) in enumerate(self.nodes,1):
                if p:self.children[p.rpartition("/")[0]].append((p.rpartition("/")[2],i,d))
        except BaseException:
            os.close(self.fd);raise
    def close(self):os.close(self.fd)
    def attr(self,i):
        _,directory,_,size,mode=self.nodes[i-1]
        return S.pack("<6Q10I",i,size,(size+511)//512,0,0,0,0,0,0,mode,2 if directory else 1,0,0,0,4096,0)
    def reply(self,op,node,data):
        if op==26:return S.pack("<IIIIHHIIHH7I",7,31,0,0,0,0,4096,1,0,0,*([0]*7))
        if not 1<=node<=len(self.nodes):raise OSError(errno.ENOENT,"inode")
        path,directory,offset,size,mode=self.nodes[node-1]
        if op==1:
            if not data.endswith(b"\0") or b"\0" in data[:-1]:raise OSError(errno.EINVAL,"name framing")
            name=os.fsdecode(data[:-1])
            if not directory or not name or "/" in name or name in (".",".."):raise OSError(errno.ENOENT,"name")
            i=self.ids.get((path+"/" if path else "")+name)
            if i is None:raise OSError(errno.ENOENT,"lookup")
            return S.pack("<4Q2I",i,1,0,0,0,0)+self.attr(i)
        if op==3:return S.pack("<QII",0,0,0)+self.attr(node)
        if op in (14,27):
            if directory!=(op==27):raise OSError(errno.EISDIR if directory else errno.ENOTDIR,"type")
            flags,=S.unpack_from("<I",data)
            if flags&os.O_ACCMODE:raise OSError(errno.EROFS,"readonly")
            return S.pack("<QII",node,1 if not directory else 0,0)
        if op in (15,28):
            handle,pos,count=S.unpack_from("<QQI",data)
            if handle!=node or count>131072:raise OSError(errno.EINVAL,"read")
            if op==15:
                if directory:raise OSError(errno.EISDIR,"read")
                return os.pread(self.fd,min(count,max(0,size-pos)),offset+min(pos,size))
            if not directory:raise OSError(errno.ENOTDIR,"readdir")
            parent=path.rpartition("/")[0]
            children=[(".",node,True),("..",self.ids[parent],True)]
            children += self.children[path]
            out=b""
            for index,(name,i,d) in enumerate(children[pos:],pos+1):
                b=os.fsencode(name);entry=S.pack("<QQII",i,index,len(b),4 if d else 8)+b;entry+=b"\0"*((-len(entry))%8)
                if len(out)+len(entry)>count:break
                out+=entry
            return out
        if op in (18,25,29,34):return b""
        if op in (4,8,9,10,11,12,13,16,21,24,35,43,45):raise OSError(errno.EROFS,"readonly")
        raise OSError(errno.ENOSYS,"unsupported")
    def serve(self,f,ready=None):
        while True:
            try:b=os.read(f,131072)
            except OSError:return
            if not b:return
            if len(b)<40:raise ValueError('short request')
            length,op,unique,node,*_=S.unpack_from("<IIQQIIII",b)
            if length!=len(b):raise ValueError('request length mismatch')
            if op in (2,42):continue
            try:out=self.reply(op,node,b[40:]);err=0
            except OSError as e:out=b"";err=e.errno
            except (ValueError,S.error):out=b"";err=errno.EINVAL
            os.write(f,S.pack("<IiQ",16+len(out),-err,unique)+out)
            if op==26 and not err and ready is not None:
                os.write(ready,b"R");os.close(ready);ready=None

def source_manifest_map(root, raw):
    from source_provenance import capture
    value=json.loads(raw)
    verify_manifest(raw,capture(Path(root),tuple(value["excludedUntracked"]),value["release"]))
    expected={e["path"]:{"sha256":e["sha256"],"executable":e["executable"]} for e in value["files"]}
    return expected
