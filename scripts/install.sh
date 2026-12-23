#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "Usage: $0 check|install preview ARTIFACT_DIR FULL_COMMIT NEW_DIRECTORY"
  echo "       $0 check-upgrade|check-rollback preview ARTIFACT_DIR FULL_COMMIT NEW_DIRECTORY FROM_VERSION TARGET_SHA256"
  echo "Use the installed Preview version and an independently reviewed target artifact digest."
  echo "Run from this checkout. check validates prerequisites and provenance only."
  echo "install creates a standalone Preview. No activation or production installation."
  echo "For development use the Go source build."
}

fail() { echo "Install error: $*" >&2; exit 1; }
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
case ${1:-} in
  check|install) expected=5 ;;
  check-upgrade|check-rollback) expected=7 ;;
  *) usage >&2; exit 2 ;;
esac
[[ $# == "$expected" ]] || { usage >&2; exit 2; }
[[ $2 == preview ]] || fail "Only preview is available. Production is NO-GO."
[[ $4 =~ ^[0-9a-f]{40}$ ]] || fail "Supply the full 40-character build commit from the release record."
[[ -d $3 ]] || fail "Supply the directory containing the artifact, SHA256SUMS and provenance."
[[ -n $5 && ! -e $5 && ! -L $5 ]] || fail "Choose a new, unused directory. Existing paths are never replaced."

for tool in uname grep git python3 realpath dirname mkdir mktemp rm cp mv cat tar chmod; do
  command -v "$tool" >/dev/null || fail "Install $tool and add it to PATH."
done
[[ $(uname -s) == Linux && $(uname -m) == aarch64 ]] || fail "Use a Linux arm64 host for this Preview."
mv --version 2>/dev/null | grep -q 'GNU coreutils' || fail "Install GNU coreutils for no-clobber staging."
root=$(cd "$(dirname "$0")/.." && pwd -P)
[[ $(git rev-parse --show-toplevel) == "$root" ]] || fail "Run inside the corresponding Git checkout."
git cat-file -e "$4^{commit}" 2>/dev/null || fail "Use the artifact's original build commit available in this checkout."
out=$(realpath -m -- "$5") || fail "Choose a resolvable output path."
case "$out/" in "$root/"*) fail "Choose a directory outside this checkout.";; esac
parent=$(dirname "$out")
while [[ ! -e $parent ]]; do parent=$(dirname "$parent"); done
[[ -d $parent && -w $parent && -x $parent ]] || fail "Choose a writable parent directory."
artifact=$(realpath -- "$3")

if [[ $1 == check* ]]; then
  bash "$root/scripts/check-preview-readiness.sh" "$artifact" "$4" ||
    fail "Verify the candidate files and matching build commit. Restore a complete artifact set and retry."
  if [[ $1 != check ]]; then
    target=$(git show "$4:scripts/preview-version") || fail "Choose a commit with a Preview version."
    [[ $7 =~ ^[0-9a-f]{64}$ ]] || fail "Provide the reviewed artifact SHA-256."
    python3 - "$1" "$6" "$target" "$artifact/tunnel-client-linux-arm64" "$7" <<'PYTHON' || fail "Keep the previous version and configuration. Verify the direction, version and independent checksum."
import hashlib
import re
import sys

def version(text):
    match = re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-preview\.(0|[1-9][0-9]*)", text)
    if not match or len(text) > 80:
        raise SystemExit("Expected a numeric X.Y.Z-preview.N version.")
    return tuple(map(int, match.groups()))

action, current, target, path, pin = sys.argv[1:]
old, new = version(current), version(target)
if old == new or (action == "check-upgrade") != (new > old):
    raise SystemExit("Requested direction does not match the version change.")
digest = hashlib.sha256()
with open(path, "rb") as stream:
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
if digest.hexdigest() != pin:
    raise SystemExit("Artifact differs from the reviewed checksum.")
PYTHON
    printf 'Preview preflight only: %s -> %s (%s)\n' "$6" "$target" "$4"
    echo "Retain the old directory and a private config snapshot. Stage only in a fresh directory."
    echo "Before any approved switch, verify the staged digest, --version and config using a copy."
    echo "On failure leave the owner running. Discard the failed selection and use the previous pair with its original config."
    echo "This check grants no activation or protected rollback approval."
  fi
  exit 0
fi

bash "$root/scripts/stage-local-preview.sh" "$artifact" "$4" "$out" ||
  fail "Check artifact integrity, build commit, disk space and destination. Retry with a fresh directory."
printf 'Verify with: %q/tunnel-client-linux-arm64 --version\n' "$out"
