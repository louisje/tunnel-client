"""Verify downloaded Go module ZIPs and record the offline cloudflared closure."""
import argparse
import json
from pathlib import Path

from dependency_provenance import INPUT_FIELDS, objects, validate_path, verify_modules
from final_build_provenance import sha
from source_provenance import canonical


def main():
    p=argparse.ArgumentParser()
    for name in ("listing","go","modules","manifest","source","output"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    raw=a.manifest.read_bytes();m=json.loads(raw)
    mainmod=dict(Path=m["module_path"],Version=m["module_version"],
        Sum=m["module_sum"],GoModSum=m["go_mod_sum"])
    allmods={m["module_path"]+"@"+m["module_version"]:mainmod}
    selected={};modules={};replacements={}
    for pkg in objects(a.listing.read_text()):
        name=pkg["ImportPath"]
        if name in selected or pkg.get("Error") or pkg.get("Incomplete") or pkg.get("DepsErrors"):
            raise ValueError("invalid package "+name)
        mod=pkg.get("Module")
        if mod and mod.get("Replace"):
            original=mod["Path"]+"@"+mod["Version"]
            mod=mod["Replace"]
            if not mod.get("Version") or not mod.get("Sum"): raise ValueError("local replacement")
            replacements[original]=mod["Path"]+"@"+mod["Version"]
        if mod and not mod.get("Main"):
            ident=mod["Path"]+"@"+mod["Version"]
            modules[ident]={k:mod[k] for k in ("Path","Version","Sum","GoModSum")}
            allmods[ident]=modules[ident]
        directory=Path(pkg["Dir"])
        if not directory.is_relative_to(a.go/"src") and not directory.is_relative_to(a.modules):
            raise ValueError("package origin")
        files={}
        for field in INPUT_FIELDS:
            for f in pkg.get(field,[]):
                validate_path(f)
                files[field+"/"+f]=sha((directory/f).read_bytes())
        selected[name]=dict(files=files,imports=sorted(pkg.get("Imports",[])))
    if m["package_path"] not in selected: raise ValueError("missing target")
    verified=verify_modules(allmods,a.modules,require_zip=True)
    closure=canonical(dict(schemaVersion=1,modules=modules,packages=selected,replacements=replacements))
    proof=canonical(dict(schemaVersion=1,sourceSHA256=sha(a.source.read_bytes()),
        manifestSHA256=sha(raw),closureSHA256=sha(closure),modules=verified))
    a.output.mkdir(exist_ok=False)
    (a.output/"cloud-zip-proof.json").write_bytes(proof)
    (a.output/"cloud-closure.json").write_bytes(closure)
    print("PASS verified",len(verified),"module ZIPs;",len(selected),"packages")
    print("closure SHA256",sha(closure),"proof SHA256",sha(proof))


if __name__=="__main__": main()
