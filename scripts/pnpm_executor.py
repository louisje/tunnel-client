"""Scoped version-only executor; caller supplies trusted manifest and snapshot."""
import hashlib,json,re,os,stat,subprocess
from pathlib import Path
from source_provenance import canonical

def validate(mount,raw,expected,pin):
    v=json.loads(raw)
    if raw!=canonical(v) or set(v)!={"schemaVersion","scope","pin","version","corepackVersion","trees","native","launchers"} or v["schemaVersion"]!=1 or v["scope"]!="local-cache-not-tarball-proof":raise ValueError("manifest schema")
    m=re.fullmatch(r"pnpm@([0-9]+\.[0-9]+\.[0-9]+)\+sha512\.[0-9a-f]{128}",pin)
    if not m or v["pin"]!=pin or v["version"]!=m[1]:raise ValueError("pin mismatch")
    root=Path(mount)
    if json.loads((root/"project/package.json").read_bytes())["packageManager"]!=pin:raise ValueError("project pin mismatch")
    actual=set()
    for folder,dirs,files in os.walk(root,onerror=lambda e: (_ for _ in ()).throw(e)):
        for name in dirs+files:
            p=Path(folder)/name
            if p.is_symlink():raise ValueError("symlink")
            if name in files:actual.add(p.relative_to(root).as_posix())
    if actual!=set(expected):raise ValueError("file set mismatch")
    for name,r in expected.items():
        p=root/name
        if not stat.S_ISREG(p.stat().st_mode) or stat.S_IMODE(p.stat().st_mode)!=(0o555 if r["executable"] else 0o444) or hashlib.sha256(p.read_bytes()).hexdigest()!=r["sha256"]:raise ValueError("snapshot mismatch "+name)
    for label,prefix in (("pnpm","cache/v1/pnpm/"+v["version"]),("corepack","corepack")):
        selected={prefix+"/"+k:{"sha256":e["sha256"],"executable":bool(e["mode"]&0o100)} for k,e in v["trees"][label].items() if "size" in e}
        if selected!={k:r for k,r in expected.items() if k.startswith(prefix+"/")}:raise ValueError("distribution binding")
    return v["version"]

def run_version(mount,raw,expected,pin,kind,trace=None):
    version=validate(mount,raw,expected,pin)
    prefix="/closure/cache/v1/pnpm/"+version
    args={"native":[prefix+"/pnpm-native"],"node":["/closure/bin/node",prefix+"/bin/pnpm.mjs"],"corepack":["/closure/bin/node","/closure/corepack/dist/corepack.js","pnpm"]}[kind]
    cmd=["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL","--clearenv","--ro-bind",str(mount),"/closure","--ro-bind",str(Path(mount)/"lib"),"/lib","--proc","/proc","--dev","/dev","--tmpfs","/tmp","--setenv","HOME","/tmp","--setenv","COREPACK_HOME","/closure/cache","--setenv","COREPACK_ENABLE_NETWORK","0","--setenv","COREPACK_ENABLE_AUTO_PIN","0","--setenv","LD_LIBRARY_PATH","/closure/lib","--chdir","/closure/project"]+args+["--pm-on-fail=ignore","--version"]
    if trace:cmd=["/usr/bin/strace","-f","-e","trace=network","-o",str(trace)]+cmd
    result=subprocess.run(cmd,capture_output=True,text=True)
    if result.returncode or result.stdout.strip()!=version or result.stderr.strip():raise ValueError("version invocation failed: "+result.stderr)
    return result.stdout
