"""Canonical native Go distribution inventory, not a signed origin receipt."""
import subprocess
import struct
import re
import tempfile
from pathlib import Path
from immutable_inputs import inventory
from source_provenance import canonical,verify_manifest

def elf_static(raw, arch="arm64"):
    if len(raw)<64 or raw[:7]!=b"\x7fELF\x02\x01\x01":
        raise ValueError("ELF identification")
    typ,machine,version,entry,phoff,shoff,flags,ehsize,phsize,phnum,*_=struct.unpack_from("<HHIQQQIHHHHHH",raw,16)
    machine_id={"arm64":183,"amd64":62}.get(arch)
    if machine_id is None or (typ,machine,version,ehsize,phsize)!=(2,machine_id,1,64,56) or not phnum or phoff<64 or phoff+phnum*56>len(raw):
        raise ValueError("ELF header")
    executable=False
    for i in range(phnum):
        kind,mode,offset,vaddr,paddr,filesz,memsz,align=struct.unpack_from("<IIQQQQQQ",raw,phoff+i*56)
        if offset+filesz>len(raw):raise ValueError("ELF segment bounds")
        if kind in (2,3):raise ValueError("dynamic or interpreter segment")
        if kind==1:
            if filesz>memsz:raise ValueError("ELF load bounds")
            if mode&1 and vaddr<=entry<vaddr+filesz:executable=True
    if not executable:raise ValueError("ELF entry not executable")
    return {"architecture":{"arm64":"AArch64","amd64":"x86-64"}[arch],"interpreter":None,"needed":[]}

def capture(root):
    root=Path(root)
    entries=inventory(root)
    from release_platform import disk_host
    host=disk_host()
    tools={}
    required=["bin/go","bin/gofmt"]+["pkg/tool/"+host.tool_directory+"/"+x for x in ("asm","cgo","compile","cover","fix","link","preprofile","vet")]
    for name in required:
        entry=entries.get(name,{})
        if not entry.get("mode",0)&0o100:raise ValueError("missing executable "+name)
        p=root/name
        tools[name]=elf_static(p.read_bytes(),host.goarch)
    scripts={}
    for name,e in entries.items():
        if not e.get("mode",0)&0o100 or "size" not in e or name in tools:continue
        if name not in ("lib/wasm/go_js_wasm_exec","lib/wasm/go_wasip1_wasm_exec"):raise ValueError("unexpected executable "+name)
        first=(root/name).read_bytes().splitlines()[0]
        if not first.startswith(b"#!"):raise ValueError("missing script interpreter")
        scripts[name]={"shebang":first.decode("ascii"),"scope":"wasm-not-native-build"}
    if len(scripts)!=2:raise ValueError("missing wasm launcher")
    version=(root/"VERSION").read_text().splitlines()[0]
    if not re.fullmatch(r"go[0-9]+\.[0-9]+\.[0-9]+",version):raise ValueError("invalid version")
    with tempfile.TemporaryDirectory() as tmp:
        actual=subprocess.check_output([str(root/"bin/go"),"version"],cwd=tmp,env={"GOROOT":str(root),"GOENV":"off","GOTOOLCHAIN":"local","GOWORK":"off"},text=True).strip()
    if actual!="go version "+version+" "+host.platform:raise ValueError("version mismatch")
    if not any(n.startswith("src/runtime/") for n in entries):raise ValueError("missing runtime sources")
    if entries!=inventory(root):raise ValueError("toolchain changed during capture")
    return {"schemaVersion":1,"scope":"native-go-distribution","target":host.platform,"files":entries,"tools":tools,"scripts":scripts,"version":version}

def verify(raw,root):
    verify_manifest(raw,capture(root))
