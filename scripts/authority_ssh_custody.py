"""Root-managed, atomically rendered restricted SSH credentials.

The authorized_keys file carries its own revocation history so a crash cannot
publish credentials without their tombstones. Existing SSH sessions are not
terminated by an authorized_keys update.
"""
import base64
import fcntl
import os
from pathlib import Path
import re
import stat
import tempfile

from authority_backup_vault import sync_dir
from authority_protected_storage import protected_ancestors, protected_file
from rollback_authority import ZERO, decode, pin, sha
from source_provenance import canonical

PREFIX = b'# tunnel-l7-ssh-custody-v1 '
ROLES = ('witness', 'recovery')


def normalize(value):
    parts = value.split()
    if len(parts) < 2 or parts[0] != 'ssh-ed25519':
        raise ValueError('Ed25519 SSH key required')
    raw = base64.b64decode(parts[1], validate=True)
    prefix = bytes.fromhex('0000000b') + b'ssh-ed25519' + bytes.fromhex('00000020')
    if len(raw) != len(prefix) + 32 or not raw.startswith(prefix):
        raise ValueError('invalid SSH public key')
    return 'ssh-ed25519 ' + base64.b64encode(raw).decode()


def render(state):
    metadata = base64.b64encode(canonical(state))
    # Keep the single metadata comment within a conservative sshd line bound.
    if len(metadata) > 4096:
        raise ValueError('SSH custody history capacity exhausted')
    lines = [PREFIX + metadata]
    for role in ROLES:
        command = state['commands'][role]
        # Commands are fixed absolute paths from root-controlled configuration.
        if not re.fullmatch(r'/usr/bin/python3 -I -B /[A-Za-z0-9_./-]+\.py /[A-Za-z0-9_./-]+', command):
            raise ValueError('invalid restricted command')
        lines.append(('restrict,command="' + command + '" ' + normalize(state['keys'][role])).encode())
    return b'\n'.join(lines) + b'\n'


def update_keys(path, expected, keys, commands):
    if os.geteuid() != 0 or set(keys) != set(ROLES) or set(commands) != set(ROLES):
        raise ValueError('root custody and complete role bindings required')
    path = Path(path)
    parent = path.parent
    protected_ancestors(parent, 0)
    st = parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
        raise ValueError('protected SSH directory required')
    fd = os.open(parent / '.ssh-custody.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077 or st.st_nlink != 1:
            raise ValueError('invalid SSH custody lease')
        fcntl.flock(fd, fcntl.LOCK_EX)
        previous = protected_file(path, 0, 1 << 20) if path.exists() else None
        if pin(expected) != (sha(previous) if previous is not None else ZERO):
            raise ValueError('SSH custody CAS rejected')
        keys = {role: normalize(keys[role]) for role in ROLES}
        if len(set(keys.values())) != len(ROLES):
            raise ValueError('independent SSH credentials required')
        retired = set()
        if previous is not None:
            first = previous.split(b'\n', 1)[0]
            if not first.startswith(PREFIX):
                raise ValueError('missing SSH custody metadata')
            old = decode(base64.b64decode(first[len(PREFIX):], validate=True))
            if set(old) != {'keys', 'commands', 'retired'} or render(old) != previous or old['commands'] != commands:
                raise ValueError('SSH custody record mismatch')
            retired = set(old['retired'])
            retired.update(value for role, value in old['keys'].items() if keys[role] != value)
        if retired.intersection(keys.values()) or len(retired) > 4096:
            raise ValueError('retired SSH credential rejected or capacity exhausted')
        raw = render(dict(keys=keys, commands=commands, retired=sorted(retired)))
        out, temp = tempfile.mkstemp(prefix='.ssh-custody-', dir=parent)
        try:
            with os.fdopen(out, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
            os.replace(temp, path)
            sync_dir(parent)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return sha(raw)
    finally:
        os.close(fd)
