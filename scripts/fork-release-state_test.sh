#!/usr/bin/env bash
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/fork-release-state.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git init -q --bare "$tmp/origin"
git init -q "$tmp/work"
cd "$tmp/work"
git config user.name test
git config user.email test@example.invalid
git remote add origin "$tmp/origin"
mkdir -p pkg/version
echo 0.0.21 > pkg/version/VERSION
git add . && git commit -qm base
base=$(git rev-parse HEAD)
echo 0.0.23 > pkg/version/VERSION
git commit -qam upstream
upstream=$(git rev-parse HEAD)
git checkout -q --detach "$base"
check() {
  actual=$(bash "$script" v0.0.23 "$upstream" "$1")
  [[ "$actual" == "$(printf 'merge=%s\npublish=%s\nsource=%s' "$2" "$3" "$4")" ]]
}
check '' true true ''
git checkout -q --detach "$upstream"
check '' false true ''
git tag v0.0.23
git push -q origin v0.0.23
check '' false true "$upstream"
check v0.0.23 false false "$upstream"
# A local tag must not override the remote source.
git tag -f v0.0.23 "$base" >/dev/null
check '' false true "$upstream"
git tag -d v0.0.23 >/dev/null
check '' false true "$upstream"
git commit --allow-empty -qm later
check '' false true "$upstream"
git checkout -q --detach "$base"
if bash "$script" v0.0.23 "$upstream" ''; then exit 1; fi
git checkout -q --detach "$upstream"
if bash "$script" v0.0.23 "$upstream" '' v0.0.23; then exit 1; fi
check '' false true "$upstream"
echo 'fork release state tests passed'
