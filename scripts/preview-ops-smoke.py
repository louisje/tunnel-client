#!/usr/bin/env python3
"""Run staged Preview pairs with an ephemeral local control plane."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.request


def run_pair(tunnel, toolkit, label):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node not found")
    tunnel = Path(tunnel).resolve(strict=True)
    toolkit = Path(toolkit).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="tc-preview-") as directory:
        root = Path(directory)
        env = {"PATH": os.environ["PATH"], "HOME": directory, "SHELL": "/bin/bash",
               "XDG_CONFIG_HOME": str(root / "config"),
               "XDG_STATE_HOME": str(root / "state"),
               "XDG_RUNTIME_DIR": directory}
        command = shlex.join([node, str(toolkit), "--mcp", "--socket", str(root / "toolkit.sock")])
        # JSON is valid YAML. Only local paths and a synthetic profile are used.
        profile = root / "profile.yaml"
        profile.write_text(json.dumps({"config_version": 1, "mcp": {
            "stdio_forwarding_mode": "multiplexed",
            "commands": [{"channel": "main", "command": command}]}}))
        info = root / "info.json"
        health_file = root / "health.url"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(url, body=None, headers=None):
            req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                         headers=headers or {})
            with opener.open(req, timeout=8) as response:
                raw = response.read()
                return response.headers, raw

        def rpc(url, method, params, request_id, session=None, protocol=None):
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            if session:
                headers["Mcp-Session-Id"] = session
            if protocol:
                headers["MCP-Protocol-Version"] = protocol
            body = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                body["id"] = request_id
            response_headers, raw = request(url, body, headers)
            if request_id is None:
                return response_headers, None
            data = [line[6:] for line in raw.splitlines() if line.startswith(b"data: ")]
            result = json.loads(data[-1] if data else raw)
            if "error" in result or result.get("id") != request_id:
                raise RuntimeError("MCP response failed")
            return response_headers, result["result"]

        with (root / "proxy.log").open("wb") as log:
            process = subprocess.Popen(
                [str(tunnel), "dev", "proxy", "--backend", "go", "--profile-file", str(profile),
                 "--health-url-file", str(health_file), "--url-file", str(info),
                 "--readiness-timeout", "15s", "--duration", "60s"],
                stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
            try:
                deadline = time.monotonic() + 20
                while not info.exists() and time.monotonic() < deadline and process.poll() is None:
                    time.sleep(0.1)
                if not info.exists():
                    raise RuntimeError("local proxy did not become ready: " +
                                       (root / "proxy.log").read_text(errors="replace")[-2500:])
                connection = json.loads(info.read_text())
                url = connection["mcp_url"]
                health_url = connection["health_url"]
                if not url.startswith("http://127.0.0.1:") or not health_url.startswith("http://127.0.0.1:"):
                    raise RuntimeError("expected loopback endpoints")
                _, health = request(health_url)
                headers, initialized = rpc(url, "initialize", {
                    "protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "preview-ops", "version": "1"}}, 1)
                session = headers.get("Mcp-Session-Id")
                protocol = initialized["protocolVersion"]
                rpc(url, "notifications/initialized", {}, None, session, protocol)
                _, listing = rpc(url, "tools/list", {}, 2, session, protocol)
                if not any(tool["name"] == "execute" for tool in listing["tools"]):
                    raise RuntimeError("execute missing from tool list")
                _, result = rpc(url, "tools/call", {"name": "execute", "arguments": {
                    "code": "printf preview-ops-ok", "timeout": 10}}, 3, session, protocol)
                if result.get("isError") or "preview-ops-ok" not in json.dumps(result):
                    raise RuntimeError("execute failed through local proxy")
                return {"pair": label, "status": "PASS", "profile_loaded": True,
                        "local_readiness": True, "initialize": True,
                        "tools_list": len(listing["tools"]), "execute": True}
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for generation in ("current", "previous"):
        parser.add_argument("--" + generation + "-tunnel", required=True)
        parser.add_argument("--" + generation + "-toolkit", required=True,
                            help="staged package/bootstrap.cjs")
    args = parser.parse_args()
    results = []
    for generation in ("previous", "current", "previous"):
        results.append(run_pair(getattr(args, generation + "_tunnel"),
                                getattr(args, generation + "_toolkit"), generation))
    print(json.dumps({"status": "PASS", "isolated_transition": results}, indent=2))
