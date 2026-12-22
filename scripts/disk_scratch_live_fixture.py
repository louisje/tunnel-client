"""Run only inside a root-owned private mount namespace."""
import errno
import os
import tempfile
from pathlib import Path
from privileged_disk_scratch import PrivilegedBackend, private_root
from trusted_disk_scratch import TrustedDiskScratchProvider

def main():
    private_root()
    with tempfile.TemporaryDirectory(prefix="tunnel-scratch-", dir="/run") as base:
        provider = TrustedDiskScratchProvider(PrivilegedBackend(base))
        volume = provider.create(object())
        try:
            volume.open()
            with (Path(volume.root) / "fill").open("wb", buffering=0) as f:
                block = bytes(1024 * 1024)
                try:
                    while True:
                        f.write(block)
                except OSError as exc:
                    if exc.errno != errno.ENOSPC:
                        raise
            (Path(volume.root) / "fill").unlink()
            (Path(volume.root) / "recovered").write_bytes(b"ok")
            print("ENOSPC and write recovery PASS", flush=True)
        finally:
            volume.close()
            volume.close()
        print("unmount and disposal PASS", flush=True)

if __name__ == "__main__":
    main()
