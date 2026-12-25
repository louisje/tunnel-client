#!/usr/bin/env bash
# Stage a verified Preview in a new directory without changing the active service.
set -Eeuo pipefail
test "$#" = 3 || { echo "Usage: $0 ARTIFACT_DIR FULL_COMMIT NEW_OUTPUT_DIR" >&2; exit 2; }
root=$(git rev-parse --show-toplevel)
source=$2
[[ "$source" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid source SHA" >&2; exit 2; }
artifact=$(realpath "$1")
out=$(realpath -m "$3")
case "$out/" in "$root/"*) echo "Output must be outside checkout" >&2; exit 1;; esac
test ! -e "$out" || { echo "Output already exists" >&2; exit 1; }
test "$(git -C "$root" show -s --format=%H "$source")" = "$source"
tree=$(git -C "$root" show -s --format=%T "$source")
parent=$(dirname "$out")
mkdir -p "$parent"
tmp=$(mktemp -d "$parent/.preview-stage.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/source" "$tmp/stage"
git -C "$root" archive "$source" -- go.mod go.sum scripts/preview-version | tar -xf - -C "$tmp/source"
version=$(cat "$tmp/source/scripts/preview-version")
python3 "$root/scripts/verify-local-preview.py" "$artifact" "$source" "$tree" "$version" "$tmp/source"
# Copy only the expected regular files, then verify the staged snapshot.
for name in tunnel-client-linux-arm64 preview-provenance.json SHA256SUMS; do
  test -f "$artifact/$name" && test ! -L "$artifact/$name" || { echo "Invalid artifact: $name" >&2; exit 1; }
  cp -- "$artifact/$name" "$tmp/stage/$name"
done
python3 "$root/scripts/verify-local-preview.py" "$tmp/stage" "$source" "$tree" "$version" "$tmp/source"
chmod 755 "$tmp/stage/tunnel-client-linux-arm64"
mv -T --no-clobber "$tmp/stage" "$out"
test ! -e "$tmp/stage" || { echo "Output appeared during staging" >&2; exit 1; }
printf 'Staged %s at %s\n' "$version" "$out"
