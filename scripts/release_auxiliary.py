"""Offline auxiliary builds over independently pinned sealed views.

Run inside the same private user/mount namespace as Disk BuildExecutor.
No acquisition or policy issuance is performed here. The caller owns the
scratch descriptor and workspace budget and must retain them through cleanup.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

from dependency_cache_sealing import inventory
from dependency_provenance import escape_module, objects, verify_modules
from final_build_provenance import decode, sha
from source_provenance import canonical
from storage_lifecycle import Manager, mount_owner
from toolchain_storage import Budget, SealedStore
from workspace_accounting import HardWorkspace
from isolated_build import filtered_command

LIMIT = 256 * 1024**2
SEALED_LIMIT = 480 * 1024**2


def view_receipt(root):
    root = Path(root).resolve(strict=True)
    files = inventory(root)
    directories = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir())
    return canonical(dict(files=files,directories=directories))


@contextmanager
def sealed_views(roots, receipts, pins, target, budget):
    """Mount only the exact independently pinned inventories."""
    if set(roots) != set(receipts) or set(roots) != set(pins) or budget.limit > SEALED_LIMIT:
        raise ValueError("auxiliary view set or budget")
    groups, dirs, limits = {}, {}, {}
    for name, root in roots.items():
        if not name.isidentifier() or sha(receipts[name]) != pins[name]:
            raise ValueError("auxiliary view pin")
        data = decode(receipts[name])
        if set(data) != {"files","directories"}:
            raise ValueError("auxiliary inventory schema")
        groups[name] = data["files"]
        dirs[name] = data["directories"]
        limits[name] = 1 + sum(f["size"] for f in groups[name].values())
    store = SealedStore(groups, roots, limits, budget, receipts, dirs)
    manager = Manager(budget)
    owner = manager.replace(store)
    try:
        with mount_owner(owner, owner.generation, target):
            yield Path(target)
    finally:
        owner.close()
        manager.reap()


def sandbox(views, work, args, *, scratch=None, extra=(), cwd="/work", env=None):
    if not Path(views).is_dir() or not Path(work).is_dir():
        raise ValueError("missing sealed mount or workspace")
    cmd = ["/usr/bin/bwrap","--unshare-all","--die-with-parent","--new-session",
        "--cap-drop","ALL","--clearenv","--proc","/proc","--dev","/dev",
        "--tmpfs","/tmp","--ro-bind",str(views),"/sealed","--bind",str(work),"/work"]
    if scratch is not None:
        if not stat.S_ISDIR(os.fstat(scratch).st_mode):
            raise ValueError("scratch descriptor")
        cmd += ["--bind-fd",str(scratch),"/scratch"]
    for src,dst in extra:
        cmd += ["--ro-bind",str(src),dst]
    for k,v in sorted((env or {}).items()):
        cmd += ["--setenv",k,v]
    cmd += ["--remount-ro","/","--chdir",cwd,*args]
    with filtered_command(cmd) as (command, fds):
        return subprocess.check_output(command, pass_fds=(*fds, *((scratch,) if scratch is not None else ())))


def node_pin(source, actual):
    expected = json.loads((Path(source)/"package.json").read_bytes())["engines"]["node"]
    if actual != "v"+expected:
        raise ValueError("Node version mismatch: expected "+expected+", got "+actual)
    return expected


def ui_build(views, parent, budget, *, esbuild_sha):
    """Rebuild UI from sealed inputs; require byte-identical committed assets."""
    import re
    if budget.limit > LIMIT or not re.fullmatch(r"[0-9a-f]{64}", esbuild_sha):
        raise ValueError("UI budget or executable pin")
    views, parent = Path(views), Path(parent)
    source = views/"src"
    from release_platform import disk_host
    host=disk_host()
    loader = "/lib/"+{"arm64":"ld-linux-aarch64.so.1","amd64":"ld-linux-x86-64.so.2"}[host.goarch]
    base_env = dict(PATH="/sealed/node/bin:/usr/bin:/bin", HOME="/work/home",
        TMPDIR="/work/tmp", CI="true", TZ="UTC", LC_ALL="C",
        COREPACK_ENABLE_NETWORK="0", ADMIN_UI_ASSETS_DIR="/work/assets")
    ws = HardWorkspace(parent, budget, budget.limit)
    try:
        work = ws.root
        for n in ("home","tmp"):
            (work/n).mkdir()
        extra = [(views/"node/lib","/lib")]
        def run(args, cwd="/work", more=()):
            return sandbox(views, work, args, extra=(*extra,*more), cwd=cwd, env=base_env)
        actual = run([loader,"--library-path","/lib","/sealed/node/bin/node","--version"]).decode().strip()
        version = node_pin(source, actual)
        package = json.loads((source/"package.json").read_bytes())["packageManager"]
        if not package.startswith("pnpm@") or "+" not in package:
            raise ValueError("pnpm pin")
        pnpm_version = package.split("@",1)[1].split("+",1)[0]
        project = work/"project"; project.mkdir()
        shutil.copyfile(source/"package.json",project/"package.json")
        shutil.copytree(source/"adminui",project/"adminui",copy_function=shutil.copyfile)
        shutil.copytree(views/"store",work/"store",copy_function=shutil.copyfile)
        # Sealed directories are read-only. The private workspace copy is writable.
        for tree in (project/"adminui",work/"store"):
            for folder,dirs,files in os.walk(tree):
                os.chmod(folder,0o700)
                for file in files: os.chmod(Path(folder)/file,0o600)
        metadata=views/"tools/metadata"
        if metadata.is_dir():
            target=work/"home/.cache/pnpm"
            target.parent.mkdir(parents=True)
            shutil.copytree(metadata,target,copy_function=shutil.copyfile)
            for folder,dirs,files in os.walk(target): os.chmod(folder,0o700)
        node = [loader,"--library-path","/lib","/sealed/node/bin/node"]
        pnpm = ["/sealed/tools/pnpm-native"]
        if run(pnpm+["--version"]).decode().strip() != pnpm_version:
            raise ValueError("pnpm version mismatch")
        run(pnpm+["install","--offline","--frozen-lockfile","--ignore-scripts",
                  "--store-dir","/work/store","--package-import-method=copy"],
            "/work/project/adminui")
        # esbuild must execute from the sealed view. Workspace remains noexec.
        candidates = {p.resolve(strict=True) for p in (project/"adminui/node_modules/.pnpm").glob(
            "*/node_modules/@esbuild/linux-"+host.goarch+"/bin/esbuild")}
        if len(candidates) != 1:
            raise ValueError("esbuild executable set")
        executable = candidates.pop()
        if not executable.is_relative_to(work) or sha(executable.read_bytes()) != esbuild_sha:
            raise ValueError("esbuild executable pin")
        sealed_exe = views/"tools/esbuild"
        if sha(sealed_exe.read_bytes()) != esbuild_sha:
            raise ValueError("sealed esbuild mismatch")
        dest = "/work/"+executable.relative_to(work).as_posix()
        addons={p.resolve(strict=True) for p in (project/"adminui/node_modules/.pnpm").glob(
            "*/node_modules/@rollup/rollup-linux-"+host.goarch+"-gnu/rollup.linux-"+host.goarch+"-gnu.node")}
        if len(addons)!=1: raise ValueError("rollup addon set")
        addon=addons.pop()
        sealed_addon=views/"tools/rollup.node"
        if not addon.is_relative_to(work) or sha(addon.read_bytes())!=sha(sealed_addon.read_bytes()):
            raise ValueError("rollup addon pin")
        addon_dest="/work/"+addon.relative_to(work).as_posix()
        run(node+["/work/project/adminui/scripts/build.mjs"], "/work/project/adminui",
            [(sealed_exe,dest),(sealed_addon,addon_dest)])
        from adminui_provenance import ASSETS
        assets = work/"assets"
        if {p.name for p in assets.iterdir()} != ASSETS:
            raise ValueError("UI output set")
        result = {n:(assets/n).read_bytes() for n in sorted(ASSETS)}
        if any(sha(raw) != sha((source/"pkg/adminui/assets"/n).read_bytes())
               for n,raw in result.items()):
            raise ValueError("generated UI differs from admitted source assets")
        return result, dict(node=version,pnpm=pnpm_version,esbuildSHA256=esbuild_sha)
    finally:
        ws.close()


def cloud_build(views, parent, budget, manifest, *, source_sha, go_view_sha, closure_pin, zip_proof, scratch, target="linux/arm64"):
    """Build from a pinned module cache with no proxy, then verify the exact bytes."""
    from dependency_provenance import hash1
    from isolated_build import filtered_command
    import fcntl
    import re
    manifest_raw = manifest
    views, manifest = Path(views), json.loads(manifest_raw, object_pairs_hook=__import__(
        "source_provenance").unique_object)
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",manifest["version"]) or not re.fullmatch(
            r"[0-9T:Z-]+",manifest["build_time"]):
        raise ValueError("cloud version flags")
    if budget.limit > LIMIT or scratch is None:
        raise ValueError("cloud workspace or scratch authority")
    if not re.fullmatch(r"[a-zA-Z0-9./_-]+", manifest["package_path"]):
        raise ValueError("cloud package path")
    path, version = manifest["module_path"], manifest["module_version"]
    from release_platform import Target, verification_mode
    target=Target(target)
    if not manifest["package_path"].startswith(path+"/") or target.platform not in manifest["platforms"]:
        raise ValueError("cloud target")
    escaped, ver = escape_module(path), escape_module(version)
    module = views/"modules"/(escaped+"@"+ver)
    gomod = views/"modules/cache/download"/escaped/"@v"/(ver+".mod")
    mod = {"Path":path,"Version":version,"Sum":manifest["module_sum"],
           "GoModSum":manifest["go_mod_sum"]}
    proof=decode(zip_proof)
    if (proof["schemaVersion"]!=1 or proof["sourceSHA256"]!=source_sha
        or proof["manifestSHA256"]!=sha(manifest_raw) or proof["closureSHA256"]!=closure_pin):
        raise ValueError("cloud ZIP proof binding")
    verified=verify_modules({path+"@"+version:mod}, views/"modules", require_zip=False)
    def check_zip(actual):
        for ident,entry in actual.items():
            pinned=proof["modules"].get(ident)
            if not pinned or pinned.get("ZipSum")!=entry["Sum"] or {
                k:v for k,v in pinned.items() if k!="ZipSum"}!=entry:
                raise ValueError("cloud ZIP proof mismatch: "+ident)
    check_zip(verified)
    sums = {tuple(line.split()) for line in (module/"go.sum").read_text().splitlines()}
    ws = HardWorkspace(parent, budget, budget.limit)
    try:
        work=ws.root
        for n in ("home","tmp"): (work/n).mkdir()
        env=dict(GOROOT="/sealed/go",GOMODCACHE="/sealed/modules",GOCACHE="/work/cache",
            TMPDIR="/scratch",HOME="/work/home",GOOS=target.goos,GOARCH=target.goarch,CGO_ENABLED="0",
            GOFLAGS="",GOWORK="off",GOTOOLCHAIN="local",GOENV="off",GOEXPERIMENT="",
            GOPROXY="off",GOSUMDB="off")
        cwd="/sealed/modules/"+escaped+"@"+ver
        def go(*args):
            return sandbox(views,work,["/sealed/go/bin/go",*args],scratch=scratch,cwd=cwd,env=env)
        effective=json.loads(go("env","-json","GOVERSION","GOOS","GOARCH","CGO_ENABLED",
            "GOFLAGS","GOWORK","GOTOOLCHAIN","GOENV","GOEXPERIMENT"))
        expected=dict(GOOS=target.goos,GOARCH=target.goarch,CGO_ENABLED="0",GOFLAGS="",GOWORK="off",
            GOTOOLCHAIN="local",GOENV="",GOEXPERIMENT="")
        if any(effective.get(k)!=v for k,v in expected.items()):
            raise ValueError("cloud effective environment")
        packages=list(objects(go("list","-mod=readonly","-trimpath","-buildvcs=false",
                                  "-deps","-json","./"+manifest["package_path"][len(path)+1:]).decode()))
        modules, selected, replacements = {}, {}, {}
        for pkg in packages:
            name=pkg["ImportPath"]
            if name in selected or pkg.get("Error") or pkg.get("Incomplete") or pkg.get("DepsErrors"):
                raise ValueError("cloud package error")
            m=pkg.get("Module")
            if m and m.get("Replace"):
                original=m["Path"]+"@"+m["Version"]
                m=m["Replace"]
                if not m.get("Version") or not m.get("Sum"): raise ValueError("cloud local replacement")
                replacements[original]=m["Path"]+"@"+m["Version"]
            if m and not m.get("Main"):
                ident=m["Path"]+"@"+m["Version"]
                if ((m["Path"],m["Version"],m.get("Sum")) not in sums or
                    (m["Path"],m["Version"]+"/go.mod",m.get("GoModSum")) not in sums):
                    raise ValueError("cloud dependency checksum: "+ident)
                modules[ident]={k:m[k] for k in ("Path","Version","Sum","GoModSum")}
            directory=Path(pkg["Dir"])
            if not directory.is_relative_to("/sealed/go/src") and not directory.is_relative_to("/sealed/modules"):
                raise ValueError("cloud package origin")
            host=views/directory.relative_to("/sealed")
            files={}
            from dependency_provenance import INPUT_FIELDS, validate_path
            for field in INPUT_FIELDS:
                for filename in pkg.get(field,[]):
                    validate_path(filename)
                    f=host/filename
                    if f.resolve()!=f or not f.is_file(): raise ValueError("cloud input path")
                    files[field+"/"+filename]=sha(f.read_bytes())
            selected[name]=dict(files=files,imports=sorted(pkg.get("Imports",[])))
        if manifest["package_path"] not in selected: raise ValueError("cloud target missing")
        check_zip(verify_modules(modules, views/"modules", require_zip=False))
        if set(proof["modules"])!=set(modules)|{path+"@"+version}:
            raise ValueError("cloud ZIP proof module set")
        closure=canonical(dict(schemaVersion=1,modules=modules,packages=selected,replacements=replacements))
        if sha(closure) != closure_pin: raise ValueError("cloud dependency closure pin")
        flags="-X main.Version="+manifest["version"]+" -X main.BuildTime="+manifest["build_time"]
        go("build","-p=1","-mod=readonly","-trimpath","-buildvcs=false","-ldflags",flags,
           "-o","/scratch/cloudflared","./"+manifest["package_path"][len(path)+1:])
        fd=os.open("cloudflared",os.O_RDONLY|os.O_NOFOLLOW,dir_fd=scratch)
        try:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size>LIMIT:
                raise ValueError("cloud binary capacity")
            with os.fdopen(os.dup(fd),"rb") as f: binary=f.read(LIMIT+1)
            if len(binary)!=st.st_size: raise ValueError("cloud output changed")
        finally: os.close(fd)
        metadata=go("version","-m","/scratch/cloudflared").decode()
        if "path\t"+manifest["package_path"] not in metadata:
            raise ValueError("cloud binary metadata")
        for mod in modules.values():
            if "\t"+mod["Path"]+"\t"+mod["Version"]+"\t"+mod["Sum"] not in metadata:
                raise ValueError("cloud binary dependency metadata")
        from release_platform import verify_executable
        verify_executable(binary,target)
        settings={"GOOS":target.goos,"GOARCH":target.goarch,"CGO_ENABLED":"0"}
        if any("\tbuild\t"+k+"="+v+"\n" not in metadata for k,v in settings.items()):
            raise ValueError("cloud binary target metadata")
        output=None
        if verification_mode(target)=="native":
            fd=os.memfd_create("verified-cloud",os.MFD_ALLOW_SEALING|os.MFD_CLOEXEC)
            try:
                with os.fdopen(os.dup(fd),"wb") as f: f.write(binary)
                os.fchmod(fd,0o555);fcntl.fcntl(fd,fcntl.F_ADD_SEALS,15)
                os.lseek(fd,0,os.SEEK_SET)
                cmd=["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL",
                     "--clearenv","--perms","0555","--ro-bind-data",str(fd),"/app",
                     "--remount-ro","/","/app","--version"]
                with filtered_command(cmd) as (args,fds):
                    output=subprocess.check_output(args,pass_fds=(*fds,fd)).decode().strip()
                if manifest["version"] not in output: raise ValueError("cloud version output")
            finally:
                os.close(fd)
        build=dict(schemaVersion=1,sourceSHA256=source_sha,goViewSHA256=go_view_sha,
            effective=effective,flags=["-p=1","-mod=readonly","-trimpath","-buildvcs=false"],
            package=manifest["package_path"],module=path+"@"+version,
            closureSHA256=sha(closure),metadataSHA256=sha(metadata.encode()),
            versionOutput=output,binarySHA256=sha(binary))
        record=canonical(dict(schemaVersion=2,platform=target.platform,
            manifestSHA256=sha(manifest_raw),
            binarySHA256=sha(binary),modulePath=path,moduleVersion=version,
            moduleSum=manifest["module_sum"],goModSum=manifest["go_mod_sum"],build=build))
        return binary,record,closure,metadata.encode()
    finally:
        ws.close()


def build_auxiliary(source_root, source_raw, plan_raw, plan_pin, roots, receipts,
                    mountpoint, workspace_parent, *, zip_proof, scratch, sealed_budget, workspace_budget):
    """Produce candidate evidence; release policy approval remains a separate step."""
    import re
    from final_build_provenance import source_binding
    from release_matrix_admission import load_policy
    from source_provenance import capture
    import adminui_provenance as ui
    if sha(plan_raw) != plan_pin:
        raise ValueError("auxiliary plan pin")
    plan=decode(plan_raw)
    fields={"schemaVersion","sourceSHA256","head","platform","flavor","viewSHA256",
            "goViewSHA256","esbuildSHA256","cloudClosureSHA256","cloudZipProofSHA256"}
    from release_platform import Target
    if set(plan)!=fields or plan["schemaVersion"]!=1:
        raise ValueError("auxiliary plan schema")
    target=Target(plan["platform"])
    flavor=plan["flavor"]
    if flavor not in ("full","runtime-cloudflared"): raise ValueError("auxiliary flavor")
    required={"src","go","modules"}
    if flavor=="full": required.update(("node","tools","store"))
    if set(roots)!=required or set(receipts)!=required or set(plan["viewSHA256"])!=required:
        raise ValueError("auxiliary view set")
    hashes=[plan["sourceSHA256"],plan["goViewSHA256"],plan["cloudClosureSHA256"],plan["cloudZipProofSHA256"],
            *plan["viewSHA256"].values()]
    if flavor=="full": hashes.append(plan["esbuildSHA256"])
    elif plan["esbuildSHA256"] is not None: raise ValueError("unexpected esbuild pin")
    if any(type(h) is not str or not re.fullmatch(r"[0-9a-f]{64}",h) for h in hashes):
        raise ValueError("auxiliary digest")
    if sha(zip_proof)!=plan["cloudZipProofSHA256"]: raise ValueError("cloud ZIP proof pin")
    if sha(source_raw)!=plan["sourceSHA256"] or canonical(capture(source_root,release=True))!=source_raw:
        raise ValueError("auxiliary clean source")
    source_binding(source_raw,decode(receipts["src"])["files"],plan["head"])
    go=decode(receipts["go"])
    origin=sha(canonical(dict(view="go",files=go["files"],directories=go["directories"])))
    go_sha=sha(canonical(dict(files=go["files"],directories=go["directories"],origin=origin)))
    if go_sha!=plan["goViewSHA256"]: raise ValueError("auxiliary Go identity")
    def selected(names):
        return ({n:roots[n] for n in names}, {n:receipts[n] for n in names},
                {n:plan["viewSHA256"][n] for n in names})
    ui_raw=None
    if flavor=="full":
        names=("src","node","tools","store")
        with sealed_views(*selected(names),mountpoint,sealed_budget) as views:
            assets,toolchain=ui_build(views,workspace_parent,workspace_budget,esbuild_sha=plan["esbuildSHA256"])
            toolchain["sealedViewsSHA256"]=sha(canonical(selected(names)[2]))
            ui_raw=canonical(ui.asset_manifest(views/"src/pkg/adminui/assets",source_raw,
                ui.source_inputs(views/"src",source_raw),toolchain))
    # Release the UI reservation before sealing Go and the module cache.
    with sealed_views(*selected(("src","go","modules")),mountpoint,sealed_budget) as views:
        from release_matrix_admission import COMPANIONS
        manifest=(views/"src"/COMPANIONS[flavor]).read_bytes()
        binary,record,closure,metadata=cloud_build(views,workspace_parent,workspace_budget,manifest,
            source_sha=plan["sourceSHA256"],go_view_sha=go_sha,
            closure_pin=plan["cloudClosureSHA256"],zip_proof=zip_proof,scratch=scratch,target=target.platform)
        return dict(ui=ui_raw,companion=binary,companionRecord=record,
                    companionManifest=manifest,cloudClosure=closure,cloudMetadata=metadata)
