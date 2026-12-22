"""Root-only backend for a dedicated private mount namespace.

The caller must run in a private mount namespace. No sudo or shell is invoked.
The base directory must be root-owned and inaccessible to unprivileged writers.
"""
import os
import fcntl
import stat
import subprocess
import tempfile
from pathlib import Path
from build_scratch_reservation import SCRATCH
from disk_scratch_authority import verify_mount


def private_root():
    if os.geteuid() != 0:
        raise PermissionError("root required")
    if os.stat("/proc/self/ns/mnt").st_ino == os.stat("/proc/1/ns/mnt").st_ino:
        raise ValueError("private mount namespace required")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        if any(x.startswith(("shared:", "master:")) for x in line.split(" - ", 1)[0].split()[6:]):
            raise ValueError("private mount propagation required")


class LoopVolume:
    def __init__(self, base, guard_fd=None):
        self.base = Path(base)
        self.guard_fd = guard_fd
        self.directory = None
        self.image_fd = None
        self.loop_fd = None
        self.loop = None
        self.attached = False
        self.mounted = False

    def _run(self, args):
        # Keep the generation lock alive if the supervisor dies during a
        # privileged provisioning or unmount subprocess.
        fds = () if self.guard_fd is None else (self.guard_fd,)
        subprocess.run(args, check=True, pass_fds=fds)

    def mount(self):
        private_root()
        st = self.base.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077 or self.base.resolve() != self.base:
            raise ValueError("protected base required")
        self.directory = Path(tempfile.mkdtemp(prefix="volume-", dir=self.base))
        self.root = self.directory / "mount"
        self.root.mkdir(mode=0o700)
        image = self.directory / "scratch.img"
        self.image_fd = os.open(image, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.posix_fallocate(self.image_fd, 0, SCRATCH)
        self._run(["/usr/sbin/mkfs.ext4", "-q", "-F", str(image)])
        control = os.open("/dev/loop-control", os.O_RDWR | os.O_NOFOLLOW)
        try:
            for _ in range(32):
                number = fcntl.ioctl(control, 0x4C82)  # LOOP_CTL_GET_FREE
                loop = "/dev/loop" + str(number)
                fd = os.open(loop, os.O_RDWR | os.O_NOFOLLOW)
                try:
                    fcntl.ioctl(fd, 0x4C00, self.image_fd)  # LOOP_SET_FD
                except OSError as exc:
                    os.close(fd)
                    if exc.errno == 16:  # EBUSY: another allocator won
                        continue
                    raise
                self.loop, self.loop_fd, self.attached = loop, fd, True
                break
            else:
                raise OSError("loop allocation contention")
        finally:
            os.close(control)
        self._run(["/usr/bin/mount", "-t", "ext4", "-o", "nodev,nosuid,noexec", self.loop, str(self.root)])
        self.mounted = True
        verify_mount(self.root, self.image_fd, self.loop_fd)

    def unmount(self):
        if self.mounted:
            verify_mount(self.root, self.image_fd, self.loop_fd)
            self._run(["/usr/bin/umount", str(self.root)])
            self.mounted = False

    def dispose(self):
        if self.mounted:
            raise ValueError("volume still mounted")
        if self.attached:
            # Verify the loop still refers to our image before detaching.
            import fcntl, struct
            if self.loop_fd is None:
                self.loop_fd = os.open(self.loop, os.O_RDWR | os.O_NOFOLLOW)
            import errno
            image = os.fstat(self.image_fd)
            try:
                info = fcntl.ioctl(self.loop_fd, 0x4C05, bytes(232))
            except OSError as exc:
                if exc.errno != errno.ENXIO:
                    raise
            else:
                dev, ino = struct.unpack_from("=QQ", info)
                if (dev, ino) == (image.st_dev, image.st_ino):
                    fcntl.ioctl(self.loop_fd, 0x4C01)  # Clear only our verified backing
                # A different backing means our association is already gone.
            os.close(self.loop_fd)
            self.loop_fd = None
            # LOOP_CLR_FD may defer detachment while another opener exists.
            import errno
            check = os.open(self.loop, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                try:
                    status = fcntl.ioctl(check, 0x4C05, bytes(232))
                except OSError as exc:
                    if exc.errno != errno.ENXIO:
                        raise
                else:
                    if struct.unpack_from("=QQ", status) == (image.st_dev, image.st_ino):
                        raise ValueError("loop detachment pending")
            finally:
                os.close(check)
            self.loop = None
            self.attached = False
        if self.image_fd is not None:
            os.close(self.image_fd)
            self.image_fd = None
        if self.directory is not None:
            image = self.directory / "scratch.img"
            image.unlink(missing_ok=True)
            root = self.directory / "mount"
            if root.exists():
                root.rmdir()
            self.directory.rmdir()
            self.directory = None


class PrivilegedBackend:
    def __init__(self, base, guard_fd=None):
        self.base = base
        self.guard_fd = guard_fd

    def create_handle(self, generation):
        return LoopVolume(self.base, self.guard_fd)
