#!/usr/bin/env python3
"""Scoped Go build identity verification; not a hermetic build attestation."""
import hashlib
import json
import re
from pathlib import Path
import subprocess

from source_provenance import capture, verify_manifest

TARGETS = {"full": "./cmd/client", "runtime": "./cmd/client-runtime",
           "runtime-cloudflared": "./cmd/client-runtime-cloudflared"}
PLATFORMS = {(os_, arch) for os_ in ("linux", "darwin", "windows")
             for arch in ("amd64", "arm64")}
FLAGS = ("-trimpath", "-buildvcs=false", "-mod=readonly")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build_environment(goos, goarch, cache, module_cache):
    if (goos, goarch) not in PLATFORMS:
        raise ValueError("unsupported platform")
    return {"GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0",
            "GOFLAGS": "", "GOWORK": "off", "GOTOOLCHAIN": "local",
            "GOENV": "off", "GOEXPERIMENT": "", "GOCACHE": str(cache),
            "GOMODCACHE": str(module_cache), "GOPROXY": "off",
            "GOSUMDB": "off"}


def run_go(go, root, env, *args):
    return subprocess.check_output([str(go), *args], cwd=root, env=env,
                                   text=True)


def identity(root, source_raw, go, env, flavor, excluded=()):
    if flavor not in TARGETS:
        raise ValueError("unsupported flavor")
    verify_manifest(source_raw, capture(root, excluded))
    expected = build_environment(env["GOOS"], env["GOARCH"],
                                 env["GOCACHE"], env["GOMODCACHE"])
    if env != expected:
        raise ValueError("unexpected build environment")
    go = Path(go).resolve(strict=True)
    keys = ("GOVERSION", "GOOS", "GOARCH", "CGO_ENABLED", "GOFLAGS",
            "GOWORK", "GOTOOLCHAIN", "GOENV", "GOEXPERIMENT",
            "GOAMD64" if env["GOARCH"] == "amd64" else "GOARM64")
    effective = json.loads(run_go(go, root, env, "env", "-json", *keys))
    for key in keys:
        if key in expected and effective.get(key) != ("" if key == "GOENV" else expected[key]):
            raise ValueError("effective environment mismatch: " + key)
    if not re.fullmatch(r"go[0-9]+\.[0-9]+\.[0-9]+", effective.get("GOVERSION", "")):
        raise ValueError("unsupported toolchain version")
    return {"schemaVersion": 1, "sourceSHA256": digest(source_raw),
            "flavor": flavor, "target": TARGETS[flavor],
            "toolchain": {"version": effective["GOVERSION"],
                          "launcherSHA256": digest(go.read_bytes())},
            "effective": effective, "flags": list(FLAGS),
            "locks": {name: digest((Path(root)/name).read_bytes())
                      for name in ("go.mod", "go.sum")},
            "environmentPolicy": "offline-go-v1"}


def verify_binary_metadata(record, output):
    lines = output.splitlines()
    if not lines or not lines[0].endswith(": "+record["toolchain"]["version"]):
        raise ValueError("binary toolchain mismatch")
    settings = {}
    package = None
    for line in lines[1:]:
        parts = line.strip().split("\t")
        if parts[0] == "path" and len(parts) == 2:
            if package is not None:
                raise ValueError("duplicate binary path")
            package = parts[1]
        if parts[0] == "build" and len(parts) == 2:
            key, sep, value = parts[1].partition("=")
            if not sep or key in settings:
                raise ValueError("invalid binary setting")
            settings[key] = value
    expected = {"GOOS": record["effective"]["GOOS"],
                "GOARCH": record["effective"]["GOARCH"], "CGO_ENABLED": "0",
                "-trimpath": "true", "-buildmode": "exe", "-compiler": "gc"}
    for key in ("GOAMD64", "GOARM64"):
        if key in record["effective"]:
            expected[key] = record["effective"][key]
    if package != "github.com/openai/tunnel-client/" + record["target"][2:]:
        raise ValueError("binary target mismatch")
    if any(settings.get(k) != v for k, v in expected.items()):
        raise ValueError("binary build settings mismatch")
    if any(k.startswith("vcs.") for k in settings):
        raise ValueError("unexpected VCS metadata")
    return settings


def verify_record(raw, actual):
    verify_manifest(raw, actual)


def linker_flags(record, head):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        raise ValueError("invalid source HEAD")
    prefix = "github.com/openai/tunnel-client/pkg/version."
    return " ".join(["-X "+prefix+"GitSHA="+head,
                     "-X "+prefix+"GoVersion="+record["toolchain"]["version"],
                     "-X '"+prefix+"BuildFlags="+" ".join(record["flags"])+"'",
                     "-X "+prefix+"Flavor="+record["flavor"]])


def verify_version_output(record, head, output):
    text = output.strip()
    if record["flavor"] == "full":
        if not text.endswith("(git sha: "+head+")"):
            raise ValueError("full client version mismatch")
    else:
        suffix = (" git sha: "+head+" go: "+record["toolchain"]["version"]+
                  " build flags: "+" ".join(record["flags"])+" flavor="+record["flavor"])
        if not text.endswith(suffix):
            raise ValueError("runtime linked metadata mismatch")
