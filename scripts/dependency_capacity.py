"""Scoped metadata projection retaining pinned versions and original policy timestamps."""
import json,hashlib
def project(raw,versions):
    header,body=raw.split(b"\n",1)
    magic,a,b=header.split()
    if magic!=b"pnpm-meta-v1":raise ValueError("metadata format")
    a,b=int(a),int(b)
    prefix=body[:a];meta=json.loads(body[a:a+b]);records=body[a+b:]
    if a<0 or b<0 or a+b>len(body):raise ValueError("metadata bounds")
    selected=[];out=bytearray();seen=set()
    for version,offset,size in meta["versions"]:
        if version in versions:
            if type(offset)!=int or type(size)!=int or offset<0 or size<=0 or offset+size>len(records):raise ValueError("record bounds")
            data=records[offset:offset+size]
            if len(data)!=size or json.loads(data)["version"]!=version or version in seen:raise ValueError("record binding")
            selected.append([version,len(out),size]);out.extend(data);seen.add(version)
    if seen!=set(versions):raise ValueError("missing pinned version")
    meta["versions"]=selected
    encoded=json.dumps(meta,separators=(",",":"),ensure_ascii=False).encode()
    return b"pnpm-meta-v1 %d %d\n"%(len(prefix),len(encoded))+prefix+encoded+out

def verify_projection(original,projected,versions,expected_sha256):
    if hashlib.sha256(original).hexdigest()!=expected_sha256:raise ValueError("original metadata pin")
    if project(original,versions)!=projected:raise ValueError("projection mismatch")
