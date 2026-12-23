"""P12.4 fixture only. No service activation or production rollback."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from preview_config import copy_config

REPO = Path(__file__).resolve().parents[1]
BINARY = "tunnel-client-linux-arm64"
OLD = "385478240bc88732b77ef3b2279471da573a1c1b"
NEW = "beed5fdeb896c97df180ee9edb9b7299816edd1d"
TOOLKIT = "0631ca025842216dc4449a57ae179b0a5b7d2d29"
PINS = {
    "old": ("f3a7aaa4c6030a9ba7a4a838d73daee275b39d2c8dae12973097984a1bc92a26",
            "fb2b2d2699e0f25c28897531b25cf790350d1688309e540e299346978ec6c7fa"),
    "new": ("f89e8b0737b26c6e9d88d0a7ed66c77e5b5fffd3e8ca4214e3a0fa96f77e0a14",
            "23e111cc0b928566d1d97682dca1f015f015a3b75463b6c61e6a7a87a8fc3d30"),
}


def stream_digest(stream):
    sha = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        sha.update(chunk)
    return sha.hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return stream_digest(stream)


def exercise(root, toolkit, staged, historical):
    env = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root),
               XDG_CONFIG_HOME=str(root), XDG_CACHE_HOME=str(root), XDG_RUNTIME_DIR=str(root),
               npm_config_offline="true", npm_config_update_notifier="false",
               CONTROL_PLANE_API_KEY="synthetic-only")
    assert root.resolve() == root and root.stat().st_mode & 0o077 == 0

    def run(*args, cwd=root, reject=None):
        proc = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=20)
        if reject:
            assert proc.returncode and reject in proc.stderr, "unexpected rejection"
        elif proc.returncode:
            raise RuntimeError(f"isolated {Path(args[0]).name} {args[1]} exited {proc.returncode}")
        return proc.stdout.decode().strip()

    def preflight(repo, action, artifact, commit, current, pin, reject=None):
        output = root / "unused"
        result = run("bash", "scripts/install.sh", action, "preview", artifact, commit,
                     output, current, pin, cwd=repo, reject=reject)
        assert not output.exists()
        if not reject:
            assert "Preview preflight only" in result
            print(repo.name, action, current, commit, pin, "PASS")

    for label in ("old", "new"):
        pair = root / label
        pair.mkdir()
        for component in ("toolkit", "tunnel"):
            shutil.copytree(staged / f"{component}-{label}", pair / component, symlinks=True)
        for link in pair.rglob("*"):
            if link.is_symlink():
                assert link.resolve(strict=True).is_relative_to(pair)
        assert digest(pair / "tunnel" / BINARY) == PINS[label][1]

    old, new = root / "old", root / "new"
    artifact = new / "toolkit/artifact"
    preflight(toolkit, "check-upgrade", artifact, TOOLKIT, "0.7.1-preview.3", PINS["new"][0])
    preflight(REPO, "check-upgrade", new / "tunnel", NEW, "0.0.24-preview.1", PINS["new"][1])
    preflight(REPO, "check-rollback", old / "tunnel", OLD, "0.0.24-preview.2", PINS["old"][1])
    preflight(toolkit, "check-rollback", artifact, TOOLKIT, "0.7.1-preview.3", PINS["new"][0], b"direction")
    preflight(REPO, "check-upgrade", new / "tunnel", NEW, "0.0.24-preview.2", PINS["new"][1], b"direction")
    preflight(REPO, "check-upgrade", new / "tunnel", NEW, "0.0.24-preview.1", "0"*64, b"reviewed checksum")
    print("Wrong direction, same version and independent digest mismatch rejected")

    # The historical baseline is evidence for a rehearsal only. Never admit
    # this checksum-only archive as a clean rollback target.
    legacy = root / "legacy"
    legacy.mkdir()
    archive = Path(shutil.copyfile(historical, legacy / historical.name))
    preflight(toolkit, "check-rollback", legacy, TOOLKIT, "0.7.1-preview.4", PINS["old"][0], b"Verify the candidate")
    for label, source in (("old", archive), ("new", next(artifact.glob("*.tar.gz")))):
        assert digest(source) == PINS[label][0]
        with tarfile.open(source, "r:gz") as tar:
            for item in tar:
                if item.isfile():
                    file = root / label / "toolkit" / item.name
                    assert file.resolve().is_relative_to(root / label / "toolkit")
                    assert stream_digest(tar.extractfile(item)) == digest(file)
    print("Historical baseline rejected for normal rollback. Both isolated package payloads match pinned archives")

    selected = root / "selected"
    profile = root / "profile.yaml"
    profile.write_text("config_version: 1\ncontrol_plane:\n  tunnel_id: tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n  api_key: env:CONTROL_PLANE_API_KEY\nmcp:\n  commands:\n    - channel: main\n      command: terminal-toolkit --headless\n")
    settings = root / ".gemini/settings.json"
    settings.parent.mkdir(mode=0o700)
    settings.write_text('{"other":true}')
    pins = {p: digest(p) for p in (settings, profile)}
    for path, pin in pins.items():
        copy_config(path, pin, root / (path.name + ".bak"))

    def select(label, config, node="node"):
        pair = root / label
        bootstrap = pair / "toolkit/package/bootstrap.cjs"
        tunnel = pair / "tunnel" / BINARY
        tk_version, tc_version, source = (("0.7.1-preview.3", "0.0.24-preview.1", OLD)
                                          if label == "old" else ("0.7.1-preview.4", "0.0.24-preview.2", NEW))
        assert digest(tunnel) == PINS[label][1]
        assert run(node, bootstrap, "--version") == "terminal-toolkit v" + tk_version
        assert run(tunnel, "--version").startswith(tc_version + "+" + source)
        env["HOME"] = str(config.parent)
        run(node, bootstrap, "setup", "--client", "gemini", "--dry-run")
        run(tunnel, "run", "--effective-config", "--profile-file", config)
        assert all(digest(p) == pin for p, pin in pins.items())
        # Publish just one pair pointer in the disposable directory.
        pending = root / "pending"
        pending.symlink_to(label)
        os.replace(pending, selected)
        assert selected.resolve() == pair
        print("Selected isolated pair", tk_version, tc_version)

    select("old", profile)
    broken = root / "bad"
    shutil.copytree(new / "tunnel", broken)
    with (broken / BINARY).open("ab") as stream:
        stream.write(b"bad")
    preflight(REPO, "check-upgrade", broken, NEW, "0.0.24-preview.1", PINS["new"][1], b"Verify the candidate")
    assert selected.resolve() == old
    print("Corrupt artifact rejected. Old pair retained")
    try:
        select("new", profile, root / "missing-node")
    except FileNotFoundError as error:
        assert Path(error.filename) == root / "missing-node"
    else:
        raise AssertionError("expected launch failure")
    assert selected.resolve() == old
    print("Missing runtime launch failed. Old pair retained")
    incompatible = root / "candidate.yaml"
    incompatible.write_text("config_version: 999\n")
    try:
        select("new", incompatible)
    except RuntimeError as error:
        assert BINARY + " run exited" in str(error)
    else:
        raise AssertionError("expected invalid configuration failure")
    assert selected.resolve() == old
    print("Invalid startup configuration rejected. Old pair retained")
    select("new", profile)
    restore_dir = root / "restored"
    restore_dir.mkdir(mode=0o700)
    (restore_dir / ".gemini").mkdir(mode=0o700)
    run(sys.executable, "-B", REPO / "scripts/preview_config.py", "restore",
        root / "profile.yaml.bak", pins[profile], restore_dir / "bad.restored", reject=b".yaml filename")
    for path, pin in pins.items():
        backup = root / (path.name + ".bak")
        restored = restore_dir / path.relative_to(root)
        for source, target in [(backup, path), (path, backup), (incompatible, restored)]:
            try:
                copy_config(source, pin, target)
            except (FileExistsError, ValueError):
                pass
            else:
                raise AssertionError("overwrite or changed input accepted")
        run(sys.executable, "-B", REPO / "scripts/preview_config.py", "restore", backup, pin, restored)
        assert digest(restored) == digest(backup) == digest(path) == pin
    print("Existing files preserved. Both snapshots restored byte-for-byte")
    select("old", restore_dir / "profile.yaml")
    for path, pin in pins.items():
        assert digest(restore_dir / path.relative_to(root)) == pin
    print("PASS isolated P12 Preview transition rehearsal. Production NO-GO")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Tests require assertions")
    toolkit, staged, historical = [Path(p).resolve(strict=True) for p in sys.argv[1:]]
    with tempfile.TemporaryDirectory(prefix="pair-") as temp:
        exercise(Path(temp), toolkit, staged, historical)
