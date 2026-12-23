"""Exercise local first use with explicit test binaries and disposable profiles."""
import json
import os
from pathlib import Path
import selectors
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def stdio_check(entry, home, env):
    # Use the exact arguments setup wrote. No shell commands or remote proxy.
    assert entry["command"] == "terminal-toolkit" and entry["args"] == ["--headless"]
    with subprocess.Popen([entry["command"], *entry["args"]], cwd=home, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child, selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        buffer = b""

        def rpc(method, params, ident=None):
            nonlocal buffer
            message = {"jsonrpc": "2.0", "method": method, "params": params}
            if ident is not None:
                message["id"] = ident
            child.stdin.write(json.dumps(message).encode() + b"\n")
            child.stdin.flush()
            if ident is None:
                return
            end = time.monotonic() + 15
            while time.monotonic() < end:
                if b"\n" not in buffer:
                    if not selector.select(max(0, end - time.monotonic())):
                        break
                    chunk = os.read(child.stdout.fileno(), 65536)
                    assert chunk and len(buffer) + len(chunk) <= 4 * 1024 * 1024
                    buffer += chunk
                    continue
                frame, buffer = buffer.split(b"\n", 1)
                response = json.loads(frame)
                if response.get("id") == ident:
                    assert "result" in response and "error" not in response
                    return response["result"]
            raise TimeoutError("local stdio response deadline")

        try:
            initialized = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "isolated-first-use", "version": "1"}}, 1)
            assert initialized["protocolVersion"]
            rpc("notifications/initialized", {})
            tools = rpc("tools/list", {}, 2)["tools"]
            assert any(tool["name"] == "sleep" for tool in tools)
            result = rpc("tools/call", {"name": "sleep", "arguments": {"milliseconds": 1}}, 3)
            assert not result.get("isError") and result["content"]
            print("PASS stdio initialize, tools/list", len(tools), "one sleep(1 ms)")
        finally:
            child.stdin.close()
            try:
                code = child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=5)
                raise
            assert code == 0
    print("PASS launcher EOF and clean exit")


def exercise(home, binaries):
    home = home.resolve(strict=True)
    profiles = home / "sample's profiles"
    config = home / ".gemini/settings.json"
    socket = home / "unused.sock"
    env = dict(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(home),
               XDG_CONFIG_HOME=str(home), XDG_STATE_HOME=str(home), XDG_RUNTIME_DIR=str(home),
               XDG_CACHE_HOME=str(home), CODEX_HOME=str(home / ".codex"),
               TERMINAL_TOOLKIT_SOCKET=str(socket), SHELL="/bin/sh",
               PATH=os.environ["PATH"], npm_config_offline="true", npm_config_update_notifier="false")
    tk, tc = "terminal-toolkit", "tunnel-client"
    assert not list(home.iterdir()) and home.stat().st_mode & 0o077 == 0
    for path in [config, profiles, socket, *[Path(env[k]) for k in env if k.endswith("HOME")]]:
        assert path.resolve().is_relative_to(home)
    for name in (tk, tc):
        assert Path(shutil.which(name, path=env["PATH"])) == binaries / name
    print("PASS empty private HOME, client paths, XDG paths, socket and launcher verified")

    def run(*args, code=0, data=b"", key=False):
        child_env = dict(env)
        if key:
            child_env["CONTROL_PLANE_API_KEY"] = "SYNTHETIC_ONLY"
        proc = subprocess.run(args, cwd=home, env=child_env, input=data,
                              capture_output=True, timeout=20)
        assert proc.returncode == code, f"{args[0]} {args[1]} returned {proc.returncode}, expected {code}"
        assert b"SYNTHETIC_ONLY" not in proc.stdout + proc.stderr
        return (proc.stdout + proc.stderr).decode()

    setup = [tk, "setup", "--client", "gemini"]
    assert "would-install" in run(*setup, "--dry-run")
    assert not config.parent.exists()
    assert "installed" in run(*setup)
    saved = config.read_bytes()
    assert "already-present" in run(*setup)
    assert config.read_bytes() == saved and not Path(str(config)+".bak").exists()
    entry = json.loads(saved)["mcpServers"][tk]
    print("PASS clean setup dry-run, install and byte-identical rerun")

    # Separate client for a pre-existing unrelated setting and a conflicting entry.
    existing = home / ".claude.json"
    original = b'{"other":{"enabled":true}}'
    existing.write_bytes(original)
    other = [tk, "setup", "--client", "claude-code"]
    assert "would-install" in run(*other, "--dry-run")
    assert existing.read_bytes() == original
    run(*other)
    assert json.loads(existing.read_bytes())["other"] == {"enabled": True}
    assert Path(str(existing)+".bak").read_bytes() == original
    edited = json.loads(existing.read_bytes())
    edited["mcpServers"][tk]["command"] = "different-launcher"
    conflict = json.dumps(edited).encode()
    existing.write_bytes(conflict)
    assert "Conflicting" in run(*other, code=1)
    assert existing.read_bytes() == conflict
    assert "unavailable" in run(tk, "status", "--socket", str(socket), code=1)
    assert not socket.exists()
    metadata = {"executionId":"12345678-1234-4123-8123-123456789abc", "startedAt":1,
                "background":True, "status":"running"}
    assert json.loads(run(tk, "diagnose", data=json.dumps(metadata).encode()))["status"] == "running"
    print("PASS existing config, backup, conflict preserved, absent socket and offline diagnose")

    selector = ["--profile", "demo", "--profile-dir", str(profiles)]
    init = [tc, "init", *selector, "--tunnel-id", "tunnel_"+"a"*32,
            "--health-listen-addr", "127.0.0.1:0", "--mcp-command"]
    assert "retry init --dry-run" in run(*init, "missing-first-use-program", "--dry-run", code=1)
    init.append("terminal-toolkit --headless")
    assert "No files written" in run(*init, "--dry-run")
    assert not profiles.exists()
    created = run(*init)
    profile = profiles / "demo.yaml"
    raw = profile.read_bytes()
    assert b"env:CONTROL_PLANE_API_KEY" in raw and b"terminal-toolkit --headless" in raw
    commands = [shlex.split(line) for line in created.splitlines() if line.startswith("  tunnel-client ")]
    assert commands[:2] == [[tc, "doctor", *selector], [tc, "run", *selector]]
    assert "already exists" in run(*init, code=1)
    assert profile.read_bytes() == raw and list(profiles.iterdir()) == [profile]
    print("PASS missing executable repair, init dry-run, quoted paths and rerun rejection")
    doctor = [tc, "doctor", *selector]
    missing = run(*doctor, "--json", code=2)
    diagnosis = json.loads(run(tc,"diagnose","doctor",data=missing.encode()))
    assert diagnosis["status"] == "configuration_error"
    assert "What to do next" in run(*doctor, "--explain", code=2)
    report = json.loads(run(*doctor, "--json", key=True))
    assert report["result"] == "ok" and shlex.split(report["next"]) == [tc, "run", *selector]
    checks = {c["id"]: c["status"] for c in report["checks"]}
    assert checks["mcp_command_executable"] == "PASS" and checks["mcp_server_reachable"] == "SKIP"
    assert json.loads(run(tc, "run", *selector, "--effective-config", key=True))
    assert profile.read_bytes() == raw and config.read_bytes() == saved
    print("PASS missing reference, doctor --explain, diagnose doctor, synthetic repair, effective-config only")
    stdio_check(entry, home, env)
    assert config.read_bytes() == saved and profile.read_bytes() == raw and not socket.exists()


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Supply a directory containing both locally built test CLIs. Assertions required.")
    with tempfile.TemporaryDirectory(prefix="first-") as temporary:
        exercise(Path(temporary), Path(sys.argv[1]).resolve(strict=True))
