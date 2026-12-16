#!/usr/bin/env bash
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/fork-push-master.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git init -q --bare "$tmp/origin"
git clone -q "$tmp/origin" "$tmp/work"
cd "$tmp/work"
git config user.name Test
git config user.email test@example.invalid
git switch -q -c master
echo base > file
git add file
git commit -qm base
git push -q origin master
echo next >> file
git commit -qam next
env -u UPSTREAM_SYNC_TOKEN bash "$script"
mkdir -p .github/workflows
echo test > .github/workflows/test.yml
git add .
git commit -qm workflow
before=$(git rev-parse origin/master)
if env -u UPSTREAM_SYNC_TOKEN bash "$script"; then exit 1; fi
[[ "$(git ls-remote origin refs/heads/master | cut -f1)" == "$before" ]]
echo 'fork push fallback tests passed'
