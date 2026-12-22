"""Report local offline prerequisites without fetching or starting a build."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--go-root",type=Path,required=True)
    p.add_argument("--modules",type=Path,required=True)
    p.add_argument("--node",type=Path,required=True)
    args=p.parse_args()
    root=Path(__file__).resolve().parent.parent
    package=json.loads((root/"package.json").read_bytes())
    node=subprocess.check_output([str(args.node),"--version"],text=True).strip()
    result={"node":{"expected":package["engines"]["node"],"actual":node.removeprefix("v")}}
    result["node"]["match"]=result["node"]["expected"]==result["node"]["actual"]
    import tempfile
    with tempfile.TemporaryDirectory() as work:
        env=dict(PATH="/usr/bin:/bin",HOME=work,GOROOT=str(args.go_root),
            GOMODCACHE=str(args.modules),GOCACHE=work+"/cache",GOPROXY="off",
            GOSUMDB="off",GOTOOLCHAIN="local",GOENV="off",GOWORK="off")
        for flavor,manifest in (("full","pkg/cloudflared/manifest.json"),
                                ("runtime-cloudflared","pkg/cloudflared/runtime/manifest.json")):
            m=json.loads((root/manifest).read_bytes())
            run=subprocess.run([str(args.go_root/"bin/go"),"mod","download","-json",
                m["module_path"]+"@"+m["module_version"]],cwd=work,env=env,
                capture_output=True,text=True)
            data=json.loads(run.stdout) if run.stdout.strip() else {}
            matched=run.returncode==0 and data.get("Sum")==m["module_sum"] and data.get("GoModSum")==m["go_mod_sum"]
            result[flavor]={"module":m["module_path"]+"@"+m["module_version"],
                "exit":run.returncode,"match":matched,"error":data.get("Error",run.stderr.strip())}
    print(json.dumps(result,indent=2))
    return 0 if result["node"]["match"] and all(result[f]["match"] for f in
        ("full","runtime-cloudflared")) else 1


if __name__=="__main__": sys.exit(main())
