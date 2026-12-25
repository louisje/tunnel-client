#!/usr/bin/env bash
set -Eeuo pipefail
root=$(git rev-parse --show-toplevel)
cd "$root"
test "$#" = 2 || { echo "Usage: build-local-preview.sh FULL_COMMIT OUTPUT_DIR" >&2; exit 2; }
source=$1
[[ "$source" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid source SHA" >&2; exit 2; }
test "$(git rev-parse HEAD)" = "$source" || { echo "HEAD mismatch" >&2; exit 1; }
test -z "$(git status --porcelain --untracked-files=normal)" || { echo "Clean checkout required" >&2; exit 1; }
out=$(realpath -m "$2")
case "$out/" in "$root/"*) echo "Output must be outside checkout" >&2; exit 1;; esac
test ! -e "$out" || { echo "Output already exists" >&2; exit 1; }
tree=$(git show -s --format=%T "$source")
parent=$(dirname "$out")
mkdir -p "$parent"
tmp=$(mktemp -d "$parent/.preview.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/source" "$tmp/output"
git archive "$source" | tar -xf - -C "$tmp/source"
cd "$tmp/source"
version=$(cat scripts/preview-version)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+-preview\.[0-9]+$ ]] || { echo "Invalid preview version" >&2; exit 1; }
mod=$(sha256sum go.mod | cut -d' ' -f1)
sum=$(sha256sum go.sum | cut -d' ' -f1)
bash scripts/compile-preview.sh "$version" "$source" "$tmp/output/tunnel-client-linux-arm64"
test "$(sha256sum go.mod | cut -d' ' -f1)" = "$mod"
test "$(sha256sum go.sum | cut -d' ' -f1)" = "$sum"
python3 - "$tmp/output" "$source" "$tree" "$version" "$(go version)" <<'PY2'
from pathlib import Path
import hashlib,json,sys
out=Path(sys.argv[1])
record={"version":sys.argv[4],"source_commit":sys.argv[2],"source_tree":sys.argv[3],
        "source_state":"clean-commit","go_version":sys.argv[5],
        "go_mod_sha256":hashlib.sha256(Path("go.mod").read_bytes()).hexdigest(),
        "go_sum_sha256":hashlib.sha256(Path("go.sum").read_bytes()).hexdigest(),
        "binary_sha256":hashlib.sha256((out/"tunnel-client-linux-arm64").read_bytes()).hexdigest()}
(out/"preview-provenance.json").write_text(json.dumps(record,indent=2,sort_keys=True)+"\n")
PY2
(cd "$tmp/output" && sha256sum tunnel-client-linux-arm64 preview-provenance.json > SHA256SUMS)
python3 scripts/verify-local-preview.py "$tmp/output" "$source" "$tree" "$version" "$tmp/source"
mv -T --no-clobber "$tmp/output" "$out"
test ! -e "$tmp/output" || { echo "Output appeared during build" >&2; exit 1; }
