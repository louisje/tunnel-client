"""Scoped version probes through manager-owned sealed mounts, not a Python sandbox."""
import hashlib,os,signal,subprocess,time,sys
from pathlib import Path
from storage_lifecycle import mount_owner
from isolated_build import filtered_command

def _command(target,kind,version):
    ui="/closure/ui";prefix=ui+"/cache/v1/pnpm/"+version
    choices={"go":["/closure/go/bin/go","version"],"node":[ui+"/bin/node","--version"],"pnpm":[prefix+"/pnpm-native","--pm-on-fail=ignore","--version"],"corepack":[ui+"/bin/node",ui+"/corepack/dist/corepack.js","pnpm","--pm-on-fail=ignore","--version"]}
    return ["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL","--clearenv","--ro-bind",str(target),"/closure","--ro-bind",str(Path(target)/"ui/lib"),"/lib","--proc","/proc","--dev","/dev","--tmpfs","/tmp","--setenv","HOME","/tmp","--setenv","GOROOT","/closure/go","--setenv","GOTOOLCHAIN","local","--setenv","XDG_CONFIG_HOME","/policy","--dir","/policy/go/telemetry","--ro-bind-data","{telemetry_fd}","/policy/go/telemetry/mode","--setenv","NODE_DISABLE_COMPILE_CACHE","1","--setenv","COREPACK_HOME",ui+"/cache","--setenv","COREPACK_ENABLE_NETWORK","0","--setenv","COREPACK_ENABLE_AUTO_PIN","0","--setenv","LD_LIBRARY_PATH",ui+"/lib","--chdir",ui+"/project"]+choices[kind]

def bounded_mounts(args,scratch):
    """Restrict special mounts; no independent writable device tmpfs."""
    args=list(args)
    i=args.index("--tmpfs");args[i:i+2]=["--bind",str(scratch),"/tmp"]
    i=args.index("--dev");args[i:i+2]=["--dir","/dev","--dev-bind","/dev/null","/dev/null","--dev-bind","/dev/zero","/dev/zero","--dev-bind","/dev/urandom","/dev/urandom","--dev-bind","/dev/random","/dev/random"]
    i=args.index("--proc");args[i+2:i+2]=["--remount-ro","/proc"]
    return args

def audit_command(args,binary,mode="historical",*,fd=None,digest=None):
    from trusted_launcher import verify
    if fd is None or digest is None:raise ValueError("launcher authority required")
    verify(fd,digest)
    i=len(args)-1-args[::-1].index(binary)
    os.lseek(fd,0,os.SEEK_SET)
    return args[:1]+["--perms","0555","--ro-bind-data",str(fd),"/audit-launcher"]+args[1:i]+["/audit-launcher",mode]+args[i:]

class ProcessPending(RuntimeError):
    def __init__(self,proc):
        super().__init__("executor process cleanup pending")
        self.proc=proc
    def diagnose(self):
        members=[]
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():continue
            try:
                fields=(entry/"stat").read_text().rsplit(")",1)[1].split()
                if int(fields[2])==self.proc.pid:
                    members.append((entry.name,fields[0],fields[1],fields[2],fields[3],fields[19]))
            except (OSError,ValueError,IndexError):continue
        print("cleanup group",self.proc.pid,"pid/state/ppid/pgid/sid/start",members,file=sys.stderr)
    def reap(self):
        if self.proc.poll() is None:return False
        try:os.killpg(self.proc.pid,0)
        except ProcessLookupError:
            self.proc.stdout.close();self.proc.stderr.close();return True
        except OSError:return False
        return False

def run(*args,**kwargs):
    raise ValueError("legacy invocation denied")

def _run(manager,generation,digest,target,kind,version,cancel=None,trace=None,workspace=None,launcher_fd=None,launcher_digest=None):
    import re
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version):raise ValueError("version")
    with manager.borrow(generation) as lease:
        owner=lease._owner
        if hashlib.sha256(owner._store.metadata).hexdigest()!=digest:raise ValueError("manifest mismatch")
        with mount_owner(owner,generation,target) as pid:
            import tempfile
            with tempfile.TemporaryFile() as policy:
                policy.write(b"off");policy.seek(0)
                command=[str(policy.fileno()) if x=="{telemetry_fd}" else x for x in _command(target,kind,version)]
                if workspace is not None:
                    command=bounded_mounts(command,workspace)
                    i=command.index("--chdir");command[i:i]=["--remount-ro","/"]
                    command=audit_command(command,command[i+4],fd=launcher_fd,digest=launcher_digest)
                with filtered_command(command) as (args,fds):
                    return _invoke(owner,generation,pid,args,tuple(fds)+(policy.fileno(),)+((launcher_fd,) if launcher_fd is not None else ()),cancel,trace)

def _invoke(owner,generation,pid,args,fds,cancel,trace):
    if trace is not None:args=["/usr/bin/strace","-f","--decode-pids=pidns","-e","trace=network,execve,execveat,openat,openat2,clone,clone3,fork,vfork,exit,exit_group","-o",str(trace)]+args
    proc=subprocess.Popen(args,pass_fds=fds,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    pending=ProcessPending(proc)
    try:
        while True:
            if cancel is not None and cancel.is_set():raise RuntimeError("executor cancelled")
            if os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT):raise RuntimeError("daemon exited")
            try:out,err=proc.communicate(timeout=.05);break
            except subprocess.TimeoutExpired:pass
        if os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT):raise RuntimeError("daemon exited")
        if proc.returncode or err:raise RuntimeError("invocation failed: "+repr(err))
        return out
    finally:
        original=sys.exc_info()[1]
        try:
            # Only signal while the unreaped leader still reserves its PID.
            if proc.returncode is None:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait(timeout=2)
            deadline=time.monotonic()+.5
            while not pending.reap():
                if time.monotonic()>=deadline:
                    pending.diagnose()
                    raise pending
                time.sleep(.01)
        except Exception as exc:
            owner.retain_pending(generation,pending)
            pending.original=original
            if original is not None:
                original.add_note("executor process cleanup pending")
                raise original from pending
            raise pending from (None if exc is pending else exc)

from toolchain_storage import Budget
_AUTHORITY_BUDGET=Budget(480*1024**2)
_WORKSPACE_BUDGET=Budget(512*1024**2)
_WORKSPACE_LIMIT=256*1024**2

class ExecutorManager:
    """Trusted provisioning boundary for cooperative callers."""
    def __init__(self,*args,**kwargs):
        raise ValueError("authority factory required")
    def _configure(self,root,expected_digest,go_version,node_pin,node_actual,pnpm_version,diagnostic=False,*,telemetry_sha256=None):
        import re,threading
        from storage_lifecycle import Manager
        from toolchain_storage import Budget
        self._budget=_AUTHORITY_BUDGET;self._manager=Manager(self._budget);self._lock=threading.Lock();self._targets=[];self._closing=False;self._uninstalled=set();self._dependency_owner=None;self._dependency_targets=[];self._workspace_reservations={};self._dependency_mode=False
        self._root=Path(root).resolve(strict=True)
        if not self._root.is_dir():raise ValueError("mount root")
        if not re.fullmatch(r"[0-9a-f]{64}",expected_digest):raise ValueError("digest")
        if node_pin!=node_actual and not diagnostic:raise ValueError("Node pin mismatch")
        self._launcher_fd=None;self._launcher_digest=None;self._telemetry_sha256=telemetry_sha256;self._digest=expected_digest;self._pnpm=pnpm_version
        self._outputs={"go":f"go version {go_version} linux/arm64","node":"v"+node_actual,"pnpm":pnpm_version,"corepack":pnpm_version}
    def build_store(self,groups,roots,limits,origins,expected_dirs=None):
        from toolchain_storage import SealedStore
        with self._lock:
            if self._closing:raise ValueError("executor closing")
            store=SealedStore(groups,roots,limits,self._budget,origins,expected_dirs)
            self._uninstalled.add(store)
            return store
    def install(self,store):
        if self._dependency_mode:raise ValueError("dependency authority only")
        from executor_authority import verify_historical_metadata
        verify_historical_metadata(store.metadata)
        if hashlib.sha256(store.metadata).hexdigest()!=self._digest:raise ValueError("trusted manifest mismatch")
        with self._lock:
            if self._closing:raise ValueError("executor closing")
            if store._lease._budget is not self._budget:raise ValueError("foreign budget")
            if store not in self._uninstalled:raise ValueError("unregistered store")
            try:return self._manager.replace(store).generation
            finally:
                if store._claimed:self._uninstalled.discard(store)
    def execute(self,generation,kind,cancel=None,*,trace=None):
        import tempfile
        if self._dependency_mode:raise ValueError("dependency authority only")
        if self._telemetry_sha256!=hashlib.sha256(b"off").hexdigest():raise ValueError("authority admission required")
        if kind not in self._outputs:raise ValueError("command admission")
        with self._lock:
            if self._closing:raise ValueError("executor closing")
            from workspace_accounting import HardWorkspace
            import uuid
            base=self._root/("workspace-"+uuid.uuid4().hex)
            workspace=HardWorkspace(base,_WORKSPACE_BUDGET,_WORKSPACE_LIMIT)
            self._workspace_reservations[base]=workspace
            target=base/"mount";scratch=base/"tmp"
            owner=self._manager._current
            try:
                target.mkdir();scratch.mkdir()
                out=_run(self._manager,generation,self._digest,target,kind,self._pnpm,cancel,trace=trace,workspace=scratch,launcher_fd=self._launcher_fd,launcher_digest=self._launcher_digest)
                if out.decode().strip()!=self._outputs[kind]:raise ValueError("version output mismatch")
                return out
            finally:
                if owner and owner.state=="QUARANTINED":self._dependency_targets.append((owner,base))
                else:
                    try:self._close_workspace(base)
                    except Exception:
                        if owner:
                            self._dependency_targets.append((owner,base))
                            owner.close()
                        raise
    def reap(self):
        with self._lock:
            self._manager.reap()
            self._reap_dependency_targets()
            self._uninstalled={s for s in self._uninstalled if s._fd is not None}
            for owner,target in self._targets[:]:
                if owner.state=="CLOSED":
                    os.rmdir(target);self._targets.remove((owner,target))
    def close(self):
        with self._lock:
            self._closing=True
            if self._launcher_fd is not None:os.close(self._launcher_fd);self._launcher_fd=None
            for store in list(self._uninstalled):
                try:store.close()
                except OSError:
                    if store._fd is not None:self._budget.retain_cleanup(store)
                    else:self._uninstalled.discard(store)
                else:self._uninstalled.discard(store)
            with self._manager._lock:
                if self._manager._current:self._manager._current.close()
            self._manager.reap()
            self._reap_dependency_targets()
            self._uninstalled={s for s in self._uninstalled if s._fd is not None}
            for owner,target in self._targets[:]:
                if owner.state=="CLOSED":
                    os.rmdir(target);self._targets.remove((owner,target))

    @classmethod
    def from_authority(cls,root,path,authority_digest,*,launcher_fd=None):
        from executor_authority import load_policy,historical_policy,dependency_policy
        policy=load_policy(path,authority_digest)
        digest=policy.pop("launcher_sha256",None)
        if policy not in (historical_policy(),dependency_policy()):raise ValueError("untrusted authority policy")
        obj=object.__new__(cls)
        obj._configure(root,**policy)
        obj._dependency_mode=policy==dependency_policy()
        if digest is not None:
            from trusted_launcher import verify
            if launcher_fd is None:raise ValueError("launcher FD required")
            verify(launcher_fd,digest)
            obj._launcher_fd=os.dup(launcher_fd);obj._launcher_digest=digest
        elif launcher_fd is not None:raise ValueError("launcher authority required")
        return obj


    def install_dependency(self,manifest,roots):
        from executor_authority import PIN
        from dependency_cache_sealing import admit
        with self._lock:
            if self._closing or not self._dependency_mode:raise ValueError("dependency authority required")
            raw=Path(manifest).read_bytes()
            s=admit(roots,raw,PIN,self._budget)
            try:self._dependency_owner=self._manager.replace(s)
            except BaseException:
                if not s._claimed:s.close()
                raise
            return self._dependency_owner.generation

    def retire_dependency(self):
        with self._lock:
            if self._dependency_owner:self._dependency_owner.close();self._dependency_owner=None
            self._manager.reap();self._reap_dependency_targets()

    def _reap_dependency_targets(self):
        import shutil
        for owner,base in self._dependency_targets[:]:
            if owner.state=="CLOSED":
                self._close_workspace(base)
                self._dependency_targets.remove((owner,base))

    def _close_workspace(self,base):
        workspace=self._workspace_reservations[base]
        workspace.close()
        del self._workspace_reservations[base]

    def execute_dependency(self,generation,kind,source,*,missing=False,cancel=None):
        import shutil,tempfile
        from executor_authority import PINS
        from isolated_build import filtered_command
        with self._lock:
            if self._closing or self._dependency_owner is None or generation is not self._dependency_owner.generation or kind not in PINS:raise ValueError("dependency admission")
            owner=self._dependency_owner
            from workspace_accounting import HardWorkspace
            import uuid
            source=Path(source);base=self._root/("workspace-"+uuid.uuid4().hex)
            workspace=HardWorkspace(base,_WORKSPACE_BUDGET,_WORKSPACE_LIMIT)
            self._workspace_reservations[base]=workspace
            try:
                target=base/"mount";target.mkdir();work=base/"work";work.mkdir();cache=base/"deps";cache.mkdir();scratch=base/"tmp";scratch.mkdir()
                for name,pin in PINS[kind].items():
                    data=(source/name).read_bytes()
                    if hashlib.sha256(data).hexdigest()!=pin:raise ValueError("project manifest mismatch")
                    (work/name).write_bytes(data)
                with mount_owner(owner,generation,target) as pid:
                    if kind=="pnpm" and not missing:
                        v=cache/"v11";v.mkdir();shutil.copytree(target/"pnpm",v/"files");shutil.copyfile(target/"sqlite/index.db",v/"index.db")
                    args=_command(target,"go" if kind=="go" else "node","12.14.0")
                    args=bounded_mounts(args,scratch)
                    binary="/closure/go/bin/go" if kind=="go" else "/closure/ui/bin/node"
                    tail=[binary,"mod","download","example.invalid/missing@v1.0.0" if missing else "github.com/google/uuid@v1.6.0"] if kind=="go" else ["/closure/ui/cache/v1/pnpm/12.14.0/pnpm-native","--pm-on-fail=ignore","install","--offline","--frozen-lockfile","--ignore-scripts","--no-trust-lockfile","--store-dir","/deps","--package-import-method=copy"]
                    args=args[:args.index(binary)-2]+["--bind",str(work),"/work","--bind",str(cache),"/deps","--ro-bind",str(target/"metadata"),"/tmp/.cache/pnpm","--setenv","GOPROXY","off","--setenv","GOSUMDB","off","--setenv","GOMODCACHE","/closure/go-cache","--setenv","GOCACHE","/tmp/gocache","--remount-ro","/","--chdir","/work"]+tail
                    with tempfile.TemporaryFile() as policy:
                        policy.write(b"off");policy.seek(0);args=[str(policy.fileno()) if x=="{telemetry_fd}" else x for x in args]
                        with filtered_command(audit_command(args,tail[0],"dependency",fd=self._launcher_fd,digest=self._launcher_digest)) as (cmd,fds):out=_invoke(owner,generation,pid,cmd,tuple(fds)+(policy.fileno(),self._launcher_fd),cancel,None)
                for name,pin in PINS[kind].items():
                    if hashlib.sha256((work/name).read_bytes()).hexdigest()!=pin:raise ValueError("project manifest changed")
                return out
            finally:
                if owner.state=="QUARANTINED":self._dependency_targets.append((owner,base))
                else:
                    try:self._close_workspace(base)
                    except Exception:
                        self._dependency_targets.append((owner,base))
                        owner.close()
                        raise
