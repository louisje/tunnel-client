"""Scoped native Node startup closure; not a complete runtime read closure."""
import hashlib,json,re,subprocess,os,struct
from pathlib import Path
from source_provenance import canonical,verify_manifest

def symlink_chain(path):
    pending=list(Path(path).absolute().parts[1:]);base=Path("/");links=[]
    while pending:
        part=pending.pop(0)
        if part=="..":base=base.parent;continue
        if part==".":continue
        candidate=base/part
        if candidate.is_symlink():
            target=os.readlink(candidate);links.append([str(candidate),target])
            if len(links)>40:raise ValueError("symlink loop")
            t=Path(target)
            if t.is_absolute():base=Path("/");pending=list(t.parts[1:])+pending
            else:pending=list(t.parts)+pending
        else:base=candidate
    return links

def enforce_pin(record,diagnostic=False):
    if not record["pinMatches"] and not diagnostic:raise ValueError("Node pin mismatch")

def file_record(path):
    p=Path(path);chain=symlink_chain(p);resolved=p.resolve(strict=True)
    if not resolved.is_file():raise ValueError("nonregular input")
    before=resolved.stat()
    with resolved.open("rb") as f:h=hashlib.file_digest(f,"sha256").hexdigest()
    if before!=resolved.stat() or p.resolve(strict=True)!=resolved or symlink_chain(p)!=chain:raise ValueError("input changed")
    return {"path":str(p),"symlinks":chain,"resolved":str(resolved),"sha256":h,"size":before.st_size,"mode":before.st_mode&0o7777}

def elf_bytes(raw):
    if len(raw)<64 or raw[:7]!=b"\x7fELF\x02\x01\x01":raise ValueError("ELF identification")
    typ,machine,ver,entry,off,sh,flags,eh,ps,pn,*_=struct.unpack_from("<HHIQQQIHHHHHH",raw,16)
    if typ not in (2,3) or (machine,ver,eh,ps)!=(183,1,64,56) or not pn or off<64 or off+pn*56>len(raw):raise ValueError("ELF header")
    loads=[];dynamic=[];interp=[]
    for i in range(pn):
        k,f,o,v,p,n,m,align=struct.unpack_from("<IIQQQQQQ",raw,off+i*56)
        if o+n>len(raw):raise ValueError("segment bounds")
        if k==1:
            if n>m:raise ValueError("load bounds")
            loads.append((v,o,n))
        if k==2:dynamic.append((o,n))
        if k==3:
            x=raw[o:o+n]
            if not x.endswith(b"\0") or b"\0" in x[:-1]:raise ValueError("interpreter framing")
            interp.append(x[:-1].decode("ascii"))
    if len(dynamic)!=1 or len(interp)>1:raise ValueError("dynamic segment count")
    o,n=dynamic[0];tags={}
    if n%16:raise ValueError("dynamic alignment")
    for i in range(o,o+n,16):
        k,v=struct.unpack_from("<qQ",raw,i)
        if k==0:break
        tags.setdefault(k,[]).append(v)
    else:raise ValueError("missing DT_NULL")
    if len(tags.get(5,[]))!=1 or len(tags.get(10,[]))!=1:raise ValueError("string table")
    addr=tags[5][0];size=tags[10][0]
    matches=[o+addr-v for v,o,n in loads if v<=addr and addr+size<=v+n]
    if len(matches)!=1:raise ValueError("string table bounds")
    table=raw[matches[0]:matches[0]+size]
    def string(i):
        if i>=len(table) or b"\0" not in table[i:]:raise ValueError("string bounds")
        return table[i:table.index(b"\0",i)].decode("ascii")
    needed=[string(i) for i in tags.get(1,[])]
    if len(set(needed))!=len(needed) or any(not x or "/" in x for x in needed):raise ValueError("dependency name")
    return {"interpreter":interp[0] if interp else None,"needed":needed,"searchPaths":[[name,string(i)] for k,name in ((15,"RPATH"),(29,"RUNPATH")) for i in tags.get(k,[])]}

def elf(path):
    return elf_bytes(Path(path).read_bytes())

def loader_map(raw):
    result={}
    for line in raw.splitlines():
        line=line.strip()
        if line.startswith("linux-vdso.so.1 "):continue
        m=re.fullmatch(r"(?:(\S+) => )?(/\S+) \(0x[0-9a-fA-F]+\)",line)
        if not m:raise ValueError("unresolved loader entry")
        name,path=m.groups();name=name or Path(path).name
        if name in result:raise ValueError("duplicate loader entry")
        result[name]=path
    return result

def capture(node,pin):
    node=Path(node)
    first=file_record(node);meta=elf(node)
    loader=meta["interpreter"]
    if loader!="/lib/ld-linux-aarch64.so.1" or meta["searchPaths"]:raise ValueError("unsupported loader policy")
    mapping=loader_map(subprocess.check_output([loader,"--list",str(node)],env={},text=True))
    libs={name:{"file":file_record(path),"elf":elf(path)} for name,path in mapping.items()}
    for entry in [meta]+[v["elf"] for v in libs.values()]:
        if entry["searchPaths"] or not set(entry["needed"])<=libs.keys():raise ValueError("incomplete startup closure")
    version=subprocess.check_output([str(node),"--version"],env={},text=True).strip()
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+",version):raise ValueError("invalid version")
    if first!=file_record(node) or any(v["file"]!=file_record(mapping[k]) for k,v in libs.items()):raise ValueError("changed closure")
    return {"schemaVersion":1,"scope":"native-node-startup","actualVersion":version[1:],"pinnedVersion":pin,"pinMatches":version[1:]==pin,"node":first,"elf":meta,"libraries":libs}

def verify(raw,node,pin):
    verify_manifest(raw,capture(node,pin))
