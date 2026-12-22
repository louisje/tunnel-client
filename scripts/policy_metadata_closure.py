"""Lockfile-bound registry record closure; registry metadata is not signed authority."""
import json,hashlib
from pathlib import Path
import yaml

def required(lock):
    result={}
    for key,entry in yaml.safe_load(lock)["packages"].items():
        name,version=key.rsplit("@",1)
        integrity=entry["resolution"]["integrity"]
        result.setdefault(name,{})[version]=integrity
    return result

def encode(pack,versions):
    records=bytearray();index=[]
    for version,integrity in sorted(versions.items()):
        record=pack["versions"][version]
        if record["version"]!=version or record["name"]!=pack["name"] or record["dist"]["integrity"]!=integrity:raise ValueError("registry record binding")
        if version not in pack["time"]:raise ValueError("missing publication time")
        data=json.dumps(record,separators=(",",":"),ensure_ascii=False).encode()
        index.append([version,len(records),len(data)]);records.extend(data)
    meta=json.dumps({"name":pack["name"],"distTags":pack.get("dist-tags",{}),"time":pack["time"],"versions":index},separators=(",",":"),ensure_ascii=False).encode()
    return b"pnpm-meta-v1 2 %d\n"%len(meta)+b"{}"+meta+records

def acquire(lock,dest):
    import urllib.request,urllib.parse,concurrent.futures
    dest=Path(dest);dest.mkdir()
    def one(item):
        name,versions=item
        url="https://registry.npmjs.org/"+urllib.parse.quote(name,safe="")
        with urllib.request.urlopen(url,timeout=15) as r:raw=r.read()
        pack=json.loads(raw)
        if pack["name"]!=name:raise ValueError("name mismatch")
        rawpath=dest.parent/"packuments"/(name+".json")
        rawpath.parent.mkdir(parents=True,exist_ok=True);rawpath.write_bytes(raw)
        data=encode(pack,versions)
        full=encode(pack,{v:r["dist"]["integrity"] for v,r in pack["versions"].items() if "integrity" in r.get("dist",{}) and v in pack["time"]})
        fp=dest.parent/"full/v12/metadata-full/https%3A+registry.npmjs.org"/(name+".jsonl")
        fp.parent.mkdir(parents=True,exist_ok=True);fp.write_bytes(full)
        p=dest/"v12/metadata-full/https%3A+registry.npmjs.org"/(name+".jsonl");p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        return name,{"source":url,"full_sha256":hashlib.sha256(full).hexdigest(),"raw_sha256":hashlib.sha256(raw).hexdigest(),"projection_sha256":hashlib.sha256(data).hexdigest(),"versions":versions}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:report=dict(pool.map(one,required(lock).items()))
    (dest.parent/"registry-manifest.json").write_text(json.dumps(report,indent=2))
if __name__=="__main__":
    import sys
    acquire(Path(sys.argv[1]).read_text(),sys.argv[2])
