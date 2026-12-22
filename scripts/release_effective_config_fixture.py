"""Collect actual diagnostic output from an independently pinned local binary.

This fixture never starts the daemon. Missing diagnostic support fails closed.
"""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

from release_artifact_integration import admit, read, pinned_read, require, sha
from source_provenance import canonical, unique_object

ENV={"CONTROL_PLANE_TUNNEL_ID":"tunnel_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
     "CONTROL_PLANE_API_KEY":"artifact-fixture-secret",
     "MCP_COMMAND":"nonexistent-artifact-probe hidden-argument"}


def run_sealed(binary, args, env=None):
    fd=os.memfd_create("release-diagnostic",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    try:
        view=memoryview(binary)
        while view:
            n=os.write(fd,view)
            if n<=0: raise ValueError("short diagnostic snapshot")
            view=view[n:]
        os.fchmod(fd,0o500)
        seals=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,seals)
        require(fcntl.fcntl(fd,fcntl.F_GET_SEALS)&seals==seals,"diagnostic snapshot seals")
        return subprocess.run([f"/proc/self/fd/{fd}",*args],env=ENV if env is None else env,pass_fds=(fd,),
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
    finally:
        os.close(fd)


def collect(root,flavor,pins,pin,bundle):
    _,build,_,_=admit(root,flavor,pins,pin)
    from release_platform import recorded_mode
    if recorded_mode(build)!="native":
        raise ValueError("native effective config acceptance required")
    hashes=json.loads(pins)
    binary=pinned_read(Path(root)/"runtime",hashes["runtime"])
    bundle=Path(bundle)
    help_result=run_sealed(binary,["run","--help"])
    help_raw=help_result.stdout+help_result.stderr
    (bundle/"diagnostic-help.txt").write_bytes(help_raw)
    supported=help_result.returncode==0 and b"--effective-config" in help_raw
    result=run_sealed(binary,["run","--effective-config"]) if supported else None
    stdout=result.stdout if result else b""
    stderr=result.stderr if result else b"diagnostic flag unavailable"
    (bundle/"diagnostic.stdout").write_bytes(stdout)
    (bundle/"diagnostic.stderr").write_bytes(stderr)
    signed=read(bundle/"signed-config.json")
    status="failed"
    if result and result.returncode==0:
        try:
            observed=json.loads(stdout,object_pairs_hook=unique_object)
            expected=json.loads(signed,object_pairs_hook=unique_object)["record"]
            if observed=={"record":expected["config"],"sha256":expected["config_sha256"]}:
                status="passed"
        except (ValueError,KeyError):
            pass
    proof=canonical(dict(schemaVersion=1,flavor=flavor,status=status,
        binarySHA256=sha(binary),signedConfigSHA256=sha(signed),helpSHA256=sha(help_raw),
        stdoutSHA256=sha(stdout),stderrSHA256=sha(stderr),supported=supported,
        exitCode=result.returncode if result else None))
    (bundle/"effective-config-proof.json").write_bytes(proof)
    return status=="passed"


def verify_proof(bundle,flavor,binary_pin):
    bundle=Path(bundle)
    proof=json.loads(read(bundle/"effective-config-proof.json"),object_pairs_hook=unique_object)
    signed=read(bundle/"signed-config.json")
    stdout=read(bundle/"diagnostic.stdout")
    require(proof["schemaVersion"]==1 and proof["flavor"]==flavor and proof["status"]=="passed"
        and proof["supported"] is True and proof["exitCode"]==0 and proof["binarySHA256"]==binary_pin
        and proof["signedConfigSHA256"]==sha(signed) and proof["stdoutSHA256"]==sha(stdout)
        and proof["stderrSHA256"]==sha(read(bundle/"diagnostic.stderr"))
        and proof["helpSHA256"]==sha(read(bundle/"diagnostic-help.txt")),
        "actual effective config evidence unavailable or mismatched")
    expected=json.loads(signed,object_pairs_hook=unique_object)["record"]
    observed=json.loads(stdout,object_pairs_hook=unique_object)
    require(observed=={"record":expected["config"],"sha256":expected["config_sha256"]},
            "actual effective config mismatch")


if __name__=="__main__":
    root,flavor,pinset,pin,bundle=sys.argv[1:]
    sys.exit(0 if collect(root,flavor,read(pinset),pin,bundle) else 1)
