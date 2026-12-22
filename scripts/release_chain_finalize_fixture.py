"""Sign and verify local-only release-chain attestations; never production keys."""
from pathlib import Path
import subprocess
import sys
from release_artifact_acceptance import SIGNER, SIGNER_PIN, HELPER, HELPER_PIN
from release_artifact_integration import read, sha, require
from release_chain_verifier import payload, verify

def main(base, source_root):
    base=Path(base)
    require(sha(read(SIGNER))==SIGNER_PIN and sha(read(HELPER))==HELPER_PIN,"fixture helper pin")
    key=subprocess.check_output([str(SIGNER),"next","public"])
    (base/"fixture-receipt-key.hex").write_text(key.hex()+"\n")
    roots={"runtime":Path("/tmp/tunnel-release-evidence.ni7i87b9/disk-build"),
      "runtime-cloudflared":Path("/tmp/tunnel-release-provision.RrYGAurr/evidence/runtime-cloudflared"),
      "full":Path("/tmp/tunnel-release-provision.RrYGAurr/evidence/full")}
    for flavor,root in roots.items():
        bundle=base/flavor
        pins=read(base/(flavor+".pins.json"));pin=(base/(flavor+".pin")).read_text().strip()
        if flavor=="full":
            import json
            source=json.loads(read(root/"source.json"))
            expected={r["path"]:r["sha256"] for r in source["files"]}["adminui/pnpm-lock.yaml"]
            lock=read(Path(source_root)/"adminui/pnpm-lock.yaml")
            require(sha(lock)==expected,"UI lock source pin")
            (bundle/"adminui").mkdir(exist_ok=True)
            (bundle/"adminui/pnpm-lock.yaml").write_bytes(lock)
        chain=bundle/"release-chain.json"
        if not (bundle/"release-chain-v1.json").exists():
            (bundle/"release-chain-v1.json").write_bytes(read(chain))
        chain.write_bytes(payload(root,flavor,pins,pin,bundle))
        sig=subprocess.check_output([str(SIGNER),"next",str(chain),"receipt"])
        (bundle/"release-chain.sig").write_bytes(sig)
        digest=sha(read(chain))
        verify(root,flavor,pins,pin,bundle,digest,key)
        (base/(flavor+".chain.pin")).write_text(digest+"\n")
        print("PASS signed release chain",flavor,digest,flush=True)

if __name__=="__main__":main(*sys.argv[1:])
