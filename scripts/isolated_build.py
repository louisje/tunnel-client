"""Linux local build sandbox prototype. Host writers remain outside its boundary."""
from pathlib import Path
from build_provenance import build_environment, TARGETS, linker_flags

def command(source,toolchain,modules,work,flavor="runtime", record=None, head=None, scratch=None, release_output=False):
    roots=[Path(p) for p in (source,toolchain,modules,work)]
    if any(p.resolve(strict=True)!=p or not p.is_dir() for p in roots):
        raise ValueError("invalid mount root")
    if any(a.is_relative_to(b) for i,a in enumerate(roots) for j,b in enumerate(roots) if i!=j):
        # Go toolchain is often inside module cache; permit only this read-only overlap.
        if any(a.is_relative_to(b) and (i,j)!=(1,2) for i,a in enumerate(roots) for j,b in enumerate(roots) if i!=j):
            raise ValueError("overlapping mount roots")
    if flavor not in TARGETS:raise ValueError("invalid flavor")
    args=["/usr/bin/bwrap","--unshare-user","--unshare-pid","--unshare-net","--unshare-ipc","--unshare-uts","--die-with-parent","--new-session","--cap-drop","ALL","--clearenv","--proc","/proc","--dev","/dev","--tmpfs","/tmp"]
    for host,target in zip(roots,("/src","/go","/modules","/work")):
        args += ["--bind" if target=="/work" else "--ro-bind",str(host),target]
    from release_platform import Target, record_target, disk_host
    disk_host()
    t=record_target(record) if record is not None else Target("linux/arm64")
    env=build_environment(t.goos,t.goarch,"/work/cache","/modules")
    env.update({"HOME":"/work/home","TMPDIR":"/tmp","GOROOT":"/go"})
    if isinstance(scratch, int):
        import os, stat
        if not stat.S_ISDIR(os.fstat(scratch).st_mode):
            raise ValueError("scratch directory descriptor")
        args += ["--bind-fd", str(scratch), "/scratch"]
        env.update({"TMPDIR":"/scratch","GOCACHE":"/work/cache" if release_output else "/scratch/cache"})
    elif scratch is not None:
        scratch=Path(scratch)
        if scratch.resolve(strict=True)!=scratch or not scratch.is_dir() or any(scratch.is_relative_to(r) or r.is_relative_to(scratch) for r in roots):raise ValueError("scratch root")
        args += ["--bind",str(scratch),"/scratch"]
        env.update({"TMPDIR":"/scratch","GOCACHE":"/scratch/cache"})
    for k,v in sorted(env.items()):args+=["--setenv",k,v]
    linked=[] if record is None else ["-ldflags",linker_flags(record,head)]
    if record is not None and record["flavor"]!=flavor:raise ValueError("record flavor mismatch")
    parallelism = ["-p=1"] if isinstance(scratch, int) else []
    if release_output and not isinstance(scratch,int): raise ValueError("release scratch required")
    output="/scratch/tunnel-client" if release_output else "/work/tunnel-client"
    return args+["--chdir","/src","/go/bin/go","build"]+parallelism+["-mod=readonly","-trimpath","-buildvcs=false"]+linked+["-o",output,TARGETS[flavor]]


from contextlib import contextmanager

@contextmanager
def filtered_command(args):
    import tempfile
    from build_seccomp import export
    with tempfile.TemporaryFile() as f:
        export(f.fileno())
        if f.tell()==0:
            raise ValueError("empty seccomp filter")
        f.seek(0)
        yield args[:1]+["--seccomp",str(f.fileno())]+args[1:], (f.fileno(),)

def run_filtered(args, stdout, stderr):
    import subprocess
    with filtered_command(args) as (command, fds):
        return subprocess.run(command,pass_fds=fds,stdout=stdout,stderr=stderr).returncode

@contextmanager
def admitted_command(inputs,generation,target,work,flavor="runtime",record=None,head=None,scratch=None,*,authorization=None,store_metadata=None,release_admission=None):
    """Keep all three sealed views leased for the caller's command lifetime."""
    with inputs.mounted(generation,target) as (roots,pid):
        if authorization is not None:
            authorization.validate(generation, store_metadata, roots, work)
        if release_admission is not None:
            release_admission.check(authorization, generation, roots)
        yield command(*roots,work,flavor=flavor,record=record,head=head,scratch=scratch,
                      release_output=release_admission is not None),pid

class BuildExecutor:
    """Local integrated build lifecycle; pending workspaces remain reserved."""
    def __init__(self, inputs, root, budget, limit, *, launcher_fd, launcher_digest, scratch_provider=None, scratch_budget=None):
        import os, threading
        from trusted_launcher import verify
        if type(limit) is not int or not 0 < limit <= 256*1024**2:
            raise ValueError("build workspace limit")
        if (scratch_provider is None)!=(scratch_budget is None):raise ValueError("scratch authority required")
        self._scratch_provider=scratch_provider
        self._scratch_budget=scratch_budget
        self.inputs=inputs
        self.root=Path(root)
        if self.root.resolve(strict=True)!=self.root or not self.root.is_dir():
            raise ValueError("build workspace root")
        self.budget=budget
        self.limit=limit
        self._digest=launcher_digest
        self._lock=threading.RLock()
        self._pending=[]
        self._closing=False
        self._shutdown=threading.Event()
        fd = os.dup(launcher_fd)
        try:
            verify(fd, launcher_digest)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    def execute_release(self, generation, authorization, admission, *, source_root, cancel=None):
        from release_matrix_admission import ReleaseAdmission
        if type(admission) is not ReleaseAdmission or self._scratch_provider is None:
            raise ValueError("release disk admission required")
        from release_matrix_admission import admit_source
        admit_source(source_root, authorization.source, admission.policy, admission.policy_pin)
        policy = admission.executable_target(authorization, generation)
        result = self.execute(generation, flavor=policy["flavor"], authorization=authorization,
                              release_admission=admission, cancel=cancel)
        result["releaseInputs"] = dict(policy=admission.policy, policySHA256=admission.policy_pin,
            ui=admission.ui_record, companion=admission.companion,
            companionManifest=admission.companion_manifest, companionRecord=admission.companion_record)
        return result

    def execute(self,generation,flavor="runtime",record=None,head=None,*,cancel=None,verify_output=None,authorization=None,release_admission=None):
        import uuid
        if release_admission is not None:
            from release_matrix_admission import ReleaseAdmission
            if type(release_admission) is not ReleaseAdmission or authorization is None or self._scratch_provider is None:
                raise ValueError("release disk authorization required")
            policy = release_admission.executable_target(authorization, generation)
            if flavor != policy["flavor"]:
                raise ValueError("release flavor mismatch")
        if self._scratch_provider is not None and authorization is None:
            raise ValueError("disk build provenance required")
        if authorization is not None:
            from final_build_provenance import FinalAuthorization, canonical
            if type(authorization) is not FinalAuthorization or verify_output is not None:
                raise ValueError("invalid final authorization or output callback")
            receipt = authorization.check(generation)
            if flavor != receipt["flavor"] or (record is not None and canonical(record) != canonical(receipt["build"])) or (head is not None and head != receipt["head"]):
                raise ValueError("build authorization mismatch")
            record, head = receipt["build"], receipt["head"]
        from workspace_accounting import HardWorkspace
        from unified_executor import bounded_mounts,audit_command,_invoke
        if self._shutdown.is_set():raise ValueError("build executor closing")
        with self._lock:
            if self._shutdown.is_set():raise ValueError("build executor closing")
            class Cancellation:
                def is_set(inner):
                    return self._shutdown.is_set() or (cancel is not None and cancel.is_set())
            cancellation=Cancellation()
            if cancellation.is_set():raise RuntimeError("executor cancelled")
            with self.inputs._manager.borrow(generation) as lease:
                owner=lease._owner
                if authorization is not None:authorization.check(generation, owner._store.metadata)
                workspace=HardWorkspace(self.root/("build-"+uuid.uuid4().hex),self.budget,self.limit)
                target=None
                scratch=None
                reservation=None
                try:
                    if self._scratch_provider is not None:
                        from build_scratch_reservation import ScratchReservation
                        reservation=ScratchReservation(self._scratch_budget,generation)
                        # Creation must be side-effect free. Keep the handle before
                        # provisioning so partial failures can be cleaned up.
                        scratch=self._scratch_provider.create(generation)
                        scratch.open()
                        # Provider retains independently opened image and loop descriptors.
                        if scratch.fd is None:
                            raise ValueError("supervisor directory descriptor required")
                    candidate=workspace.root.with_name(workspace.root.name+"-mount")
                    candidate.mkdir(mode=0o700)
                    target=candidate
                    with admitted_command(self.inputs,generation,target,workspace.root,flavor,record,head,scratch.fd if scratch else None,authorization=authorization,store_metadata=owner._store.metadata,release_admission=release_admission) as (args,pid):
                        args=bounded_mounts(args,workspace.root)
                        i=args.index("--chdir")
                        args[i:i]=["--remount-ro","/"]
                        args=audit_command(args,"/go/bin/go","build-disk" if scratch else "build",fd=self._fd,digest=self._digest)
                        with filtered_command(args) as (cmd,fds):
                            output = _invoke(owner,generation,pid,cmd,tuple(fds)+(self._fd,)+((scratch.fd,) if scratch else ()),cancellation,None)
                        if cancellation.is_set():raise RuntimeError("executor cancelled")
                        if release_admission is not None:
                            # Reclaim the bounded Go cache before copying the output
                            # from the owned scratch descriptor into the workspace.
                            import os, shutil, stat
                            cache=workspace.root/"cache"
                            if cache.exists(): shutil.rmtree(cache)
                            source_fd=os.open("tunnel-client",os.O_RDONLY|os.O_NOFOLLOW,dir_fd=scratch.fd)
                            try:
                                before=os.fstat(source_fd)
                                if not stat.S_ISREG(before.st_mode) or before.st_size>self.limit:
                                    raise ValueError("release output capacity")
                                with os.fdopen(os.dup(source_fd),"rb") as src, (workspace.root/"tunnel-client").open("xb") as dst:
                                    remaining=before.st_size
                                    while remaining:
                                        chunk=src.read(min(1024*1024,remaining))
                                        if not chunk: raise ValueError("release output truncated")
                                        dst.write(chunk);remaining-=len(chunk)
                                after=os.fstat(source_fd)
                                if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                                    raise ValueError("release output changed")
                            finally: os.close(source_fd)
                        # Trusted verifier prepares a detached result; publication belongs to caller.
                        if authorization is not None:
                            roots = tuple(target / name for name in ("src", "go", "modules"))
                            result = authorization.verify_output(workspace.root / "tunnel-client", roots)
                        else:
                            result = verify_output(workspace.root / "tunnel-client") if verify_output is not None else output
                finally:
                    if owner.state=="QUARANTINED":
                        if reservation is not None:reservation.quarantine()
                        self._pending.append((owner,workspace,target,scratch,reservation))
                    else:
                        try:
                            if target is not None:target.rmdir();target=None
                            workspace.close()
                            if scratch is not None:
                                scratch.close()  # Must confirm unmount and disposal.
                            if reservation is not None:
                                reservation.release_after_cleanup(unmounted=True,disposed=True)
                        except Exception:
                            if reservation is not None and scratch is not None:reservation.quarantine()
                            self._pending.append((owner,workspace,target,scratch,reservation))
                            owner.close()
                            raise
            if cancellation.is_set():raise RuntimeError("executor cancelled")
            return result

    def reap(self):
        with self._lock:
            self.inputs.reap()
            for owner,workspace,target,scratch,reservation in self._pending[:]:
                if owner.state=="CLOSED":
                    if target is not None:
                        target.rmdir()
                        self._pending[self._pending.index((owner,workspace,target,scratch,reservation))]=(owner,workspace,None,scratch,reservation)
                        target=None
                    workspace.close()
                    if scratch is not None:
                        scratch.close()
                    if reservation is not None:
                        reservation.release_after_cleanup(unmounted=True,disposed=True)
                    self._pending.remove((owner,workspace,target,scratch,reservation))

    def close(self):
        import os
        self._shutdown.set()
        with self._lock:
            self._closing=True
            try:
                self.inputs.close()
            finally:
                if self._fd is not None:
                    fd, self._fd = self._fd, None
                    os.close(fd)
            self.reap()
