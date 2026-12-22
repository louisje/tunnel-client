"""Verify a provisioned ext4 loop mount against an independently opened image."""
import fcntl
import os
import stat
import struct
from pathlib import Path
from build_scratch_reservation import SCRATCH

def verify_mount(root, image_fd, loop_fd):
    root = Path(root)
    if root.resolve(strict=True) != root:
        raise ValueError("noncanonical mount")
    image = os.fstat(image_fd)
    loop = os.fstat(loop_fd)
    if not stat.S_ISREG(image.st_mode) or image.st_size != SCRATCH:
        raise ValueError("scratch image size or type")
    if not stat.S_ISBLK(loop.st_mode) or os.major(loop.st_rdev) != 7:
        raise ValueError("loop device required")
    # Linux loop_info64 starts with backing device, inode, rdevice, offset, sizelimit.
    info = fcntl.ioctl(loop_fd, 0x4C05, bytes(232))
    device, inode, _, offset, limit = struct.unpack_from("=QQQQQ", info)
    if (device, inode) != (image.st_dev, image.st_ino) or offset or limit not in (0, SCRATCH):
        raise ValueError("loop backing identity")
    mounted = root.stat()
    if mounted.st_dev != loop.st_rdev:
        raise ValueError("mount device mismatch")
    escaped = str(root).replace("\\","\\134").replace(" ","\\040").replace("\t","\\011").replace("\n","\\012")
    matches = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left, right = line.split(" - ", 1)
        fields, fs = left.split(), right.split()
        if fields[4] == escaped:
            matches.append((fields, fs))
    if len(matches) != 1:
        raise ValueError("ambiguous mount")
    fields, fs = matches[0]
    if fields[3] != "/" or fs[0] != "ext4" or not {"rw","nodev","nosuid","noexec"} <= set(fields[5].split(",")):
        raise ValueError("mount policy")
    capacity = os.statvfs(root)
    if not capacity.f_frsize or capacity.f_blocks * capacity.f_frsize > SCRATCH:
        raise ValueError("mount capacity")
    return mounted.st_dev
