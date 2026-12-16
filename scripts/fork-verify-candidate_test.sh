#!/usr/bin/env bash
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/fork-verify-candidate.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git init -q --bare "$tmp/origin"
git init -q --bare "$tmp/upstream"
git init -q "$tmp/work"
cd "$tmp/work"
git config user.name Test
git config user.email test@example.invalid
git switch -qc master
mkdir -p pkg/version
echo 0.0.23 > pkg/version/VERSION
git add .
git commit -qm base
base=$(git rev-parse HEAD)
git remote add origin "$tmp/origin"
git push -q origin master
git tag v0.0.23
git push -q "$tmp/upstream" refs/tags/v0.0.23
git config url."$tmp/upstream".insteadOf https://github.com/openai/tunnel-client.git
echo candidate > marker
git add marker
git commit -qm candidate
source=$(git rev-parse HEAD)
git update-ref refs/heads/verified-candidate HEAD
mkdir "$tmp/dist"
git bundle create "$tmp/dist/candidate.bundle" refs/heads/verified-candidate
for target in darwin-amd64 linux-amd64 linux-arm64 windows-amd64; do touch "$tmp/dist/tunnel-client-$target.zip"; done
git checkout -q --detach "$base"
export TAG=v0.0.23 SOURCE_SHA="$source" UPSTREAM_SHA="$base" MERGE=true
bash "$script" "$tmp/dist"
[[ "$(git rev-parse HEAD)" == "$base" && ! -e marker ]]
if SOURCE_SHA="$base" bash "$script" "$tmp/dist"; then exit 1; fi
if MERGE=false bash "$script" "$tmp/dist"; then exit 1; fi
rm "$tmp/dist/tunnel-client-linux-amd64.zip"
if bash "$script" "$tmp/dist"; then exit 1; fi
echo 'candidate isolation tests passed'
