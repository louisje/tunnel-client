"""Inspect effective Linux limits. Missing delegated controllers fail closed."""
import json
import os
from pathlib import Path
import resource


def inspect():
    entry = next((line.split("::", 1)[1] for line in
                  Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::")), None)
    if entry is None or not entry.startswith("/") or ".." in Path(entry).parts:
        raise ValueError("unified cgroup required")
    root = Path("/sys/fs/cgroup") / entry.lstrip("/")
    def read(name):
        try:
            return (root / name).read_text().strip()
        except FileNotFoundError:
            return None
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    return dict(cgroup=entry, memory=read("memory.max"), pids=read("pids.max"),
                cpu=read("cpu.max"), swap=read("memory.swap.max"), uid=os.getuid(), noNewPrivs=int(status["NoNewPrivs"]),
                effectiveCaps=int(status["CapEff"].strip(), 16),
                nofile=resource.getrlimit(resource.RLIMIT_NOFILE)[0])


def enforce(*, memory=256 << 20, pids=32, cpu_percent=50, nofile=128):
    report = inspect()
    failures = []
    for name, limit in (("memory", memory), ("pids", pids), ("nofile", nofile)):
        value = report[name]
        if value is None or value == "max" or value == resource.RLIM_INFINITY or int(value) > limit or int(value) < 1:
            failures.append(name)
    cpu = report["cpu"]
    if cpu is None or cpu.split()[0] == "max":
        failures.append("cpu")
    else:
        quota, period = map(int, cpu.split())
        if quota * 100 > period * cpu_percent:
            failures.append("cpu")
    if report["swap"] != "0":
        failures.append("swap")
    if report["uid"] == 0 or report["noNewPrivs"] != 1 or report["effectiveCaps"] != 0:
        failures.append("privileges")
    if failures:
        raise ValueError("host policy not enforced: " + ",".join(failures))
    return report


if __name__ == "__main__":
    print(json.dumps(inspect(), sort_keys=True), flush=True)
    enforce()


def enforce_filesystem(path, *, max_bytes=128 << 20, min_free=8 << 20):
    """Require a dedicated bounded filesystem at the private state directory.

    Mount provisioning and protection are host administrator responsibilities.
    A bind mount on the root filesystem does not satisfy this contract.
    """
    import stat
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("canonical state mount required")
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise ValueError("private state mount required")
    if s.st_dev == path.parent.stat().st_dev or s.st_dev == Path('/').stat().st_dev:
        raise ValueError("dedicated state filesystem required")
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    encoded = str(path).replace('\\', '\\134').replace(' ', '\\040').replace('\t', '\\011').replace('\n', '\\012')
    if not any(line.split()[4] == encoded for line in mounts):
        raise ValueError("state directory must be a filesystem mount point")
    fs = os.statvfs(path)
    capacity, available = fs.f_blocks * fs.f_frsize, fs.f_bavail * fs.f_frsize
    if fs.f_flag & os.ST_RDONLY or not 0 < capacity <= max_bytes or available < min_free:
        raise ValueError("filesystem capacity or reserve policy failed")
    return dict(capacity=capacity, available=available)
