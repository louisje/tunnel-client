"""Bounded descriptor transport for a single authenticated local supervisor."""
import array
import os
import socket
import struct

def send_directory(sock, fd, generation):
    if not isinstance(generation, bytes) or len(generation) != 32:
        raise ValueError("generation must be 32 bytes")
    if sock.type & 0xf != socket.SOCK_SEQPACKET:
        raise ValueError("sequenced packet socket required")
    sent = sock.sendmsg([generation], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))])
    if sent != 32:
        raise OSError("short descriptor message")

def receive_directory(sock, expected_generation, expected_uid):
    if not isinstance(expected_generation, bytes) or len(expected_generation) != 32:
        raise ValueError("generation must be 32 bytes")
    if sock.type & 0xf != socket.SOCK_SEQPACKET:
        raise ValueError("sequenced packet socket required")
    _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != expected_uid:
        raise PermissionError("unexpected supervisor")
    data, ancillary, flags, _ = sock.recvmsg(32, socket.CMSG_SPACE(array.array("i").itemsize), socket.MSG_CMSG_CLOEXEC)
    descriptors = []
    try:
        for level, kind, value in ancillary:
            if level != socket.SOL_SOCKET or kind != socket.SCM_RIGHTS:
                raise ValueError("unexpected ancillary data")
            values = array.array("i")
            values.frombytes(value[:len(value) - len(value) % values.itemsize])
            descriptors.extend(values)
        if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or data != expected_generation or len(descriptors) != 1:
            raise ValueError("invalid supervisor response")
        import stat
        if not stat.S_ISDIR(os.fstat(descriptors[0]).st_mode):
            raise ValueError("directory required")
        return descriptors.pop()
    finally:
        for fd in descriptors:
            os.close(fd)
