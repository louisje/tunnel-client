#!/usr/bin/env bash
# Verify local Preview artifacts without installing or publishing them.
set -Eeuo pipefail
test "$#" = 2 || { echo "Usage: $0 ARTIFACT_DIR FULL_COMMIT" >&2; exit 2; }
root=$(git rev-parse --show-toplevel)
source=$2
[[ "$source" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid source SHA" >&2; exit 2; }
test "$(git -C "$root" show -s --format=%H "$source")" = "$source"
tree=$(git -C "$root" show -s --format=%T "$source")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -C "$root" archive "$source" -- go.mod go.sum scripts/preview-version | tar -xf - -C "$tmp"
version=$(cat "$tmp/scripts/preview-version")
python3 "$root/scripts/verify-local-preview.py" "$1" "$source" "$tree" "$version" "$tmp"
printf 'Local artifact: PASS (%s, %s)\nRemote CI: DEFERRED (not queried)\nPublication: NO-GO\n' "$version" "$source"
