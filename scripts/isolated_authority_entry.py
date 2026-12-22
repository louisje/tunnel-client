"""Isolated fixture entry point, deployed into the verified read-only code tree."""
import os
from pathlib import Path
import select
import socket
import sys

from authority_unix_transport import serve
from rollback_authority import AuthorityServer


def main(args):
    db, registry, receipt, writer, sock, ready, stop, drop, stopped = args
    ready, stop, drop, stopped = map(int, (ready, stop, drop, stopped))
    def reply():
        if select.select([drop], [], [], 0)[0]:
            os.read(drop, 1)
            return False
        return True
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(sock)
        Path(sock).chmod(0o666)
        listener.listen()
        os.write(ready, b"R")
        os.close(ready)
        serve(listener, AuthorityServer(db, registry, receipt, bytes.fromhex(writer)), 0, stop, reply)
    os.write(stopped, b"S")
