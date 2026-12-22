"""Cooperative staging contract for pinned dependency inputs."""
import hashlib,stat
from pathlib import Path
NAMES=("go.mod","go.sum","package.json","pnpm-lock.yaml")
def verify(root,pins):
    root=Path(root)
    if set(pins)!=set(NAMES):raise ValueError("manifest coverage")
    for name in NAMES:
        p=root/name
        if not stat.S_ISREG(p.lstat().st_mode) or hashlib.sha256(p.read_bytes()).hexdigest()!=pins[name]:
            raise ValueError("dependency input mismatch: "+name)
def stage(source,workspace,pins):
    verify(source,pins)
    workspace=Path(workspace)
    workspace.mkdir(mode=0o700)
    for name in NAMES:
        with (workspace/name).open("xb") as f:f.write((Path(source)/name).read_bytes())
    verify(workspace,pins)
