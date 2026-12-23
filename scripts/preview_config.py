"""Copy a reviewed Preview config or restore its bytes into a new private file."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from rollback_transaction import Transaction


def copy_config(source, expected, destination):
    # Reuse the bounded regular-file reader only. No protected transaction
    # or service state is opened by this offline operation.
    parent = destination.parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or parent.resolve() != parent.absolute()):
        raise ValueError("private destination required")
    data = Transaction.snapshot(source, 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("configuration changed")
    with tempfile.NamedTemporaryFile(dir=parent) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        # Publish only complete files. Never replace a file or a dangling link.
        os.link(temp.name, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["snapshot", "restore"])
    parser.add_argument("source", type=Path)
    parser.add_argument("sha256", help="Reviewed original configuration SHA-256")
    parser.add_argument("new_copy", type=Path, help="Unused path in an existing private directory")
    args = parser.parse_args()
    if args.operation == "restore" and args.source.name.endswith(".yaml.bak") and args.new_copy.suffix != ".yaml":
        parser.exit(1, "Restore the profile into a fresh private directory with its original .yaml filename.\n")
    try:
        copy_config(args.source, args.sha256, args.new_copy)
    except (ValueError, OSError):
        parser.exit(1, "Copy refused. Check the original digest, regular file (1 byte to 1 MiB), private directory and unused filename. Keep the previous configuration.\n")
    print(args.operation, "complete. Validate compatibility on this copy. No configuration activated.")


if __name__ == "__main__":
    main()
