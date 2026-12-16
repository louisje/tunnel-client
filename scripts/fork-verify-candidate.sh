#!/usr/bin/env bash
set -euo pipefail
dir=$1
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ && "$UPSTREAM_SHA" =~ ^[0-9a-f]{40}$ ]]
[[ "$MERGE" == true || "$MERGE" == false ]]
git fetch origin master
git fetch --no-tags https://github.com/openai/tunnel-client.git "refs/tags/$TAG"
[[ "$(git rev-parse 'FETCH_HEAD^{commit}')" == "$UPSTREAM_SHA" ]]
git bundle verify "$dir/candidate.bundle"
git -c core.hooksPath=/dev/null fetch --no-tags "$dir/candidate.bundle" refs/heads/verified-candidate
[[ "$(git rev-parse FETCH_HEAD)" == "$SOURCE_SHA" ]]
git merge-base --is-ancestor "$UPSTREAM_SHA" "$SOURCE_SHA"
[[ "$(git show "$SOURCE_SHA:pkg/version/VERSION" | tr -d '\r\n')" == "${TAG#v}" ]]
if [[ "$MERGE" == true ]]; then
  git merge-base --is-ancestor origin/master "$SOURCE_SHA"
else
  git merge-base --is-ancestor "$SOURCE_SHA" origin/master
fi
for target in darwin-amd64 linux-amd64 linux-arm64 windows-amd64; do
  [[ -f "$dir/tunnel-client-$target.zip" && ! -L "$dir/tunnel-client-$target.zip" ]]
done
[[ "$(find "$dir" -maxdepth 1 -name 'tunnel-client-*.zip' | wc -l | tr -d ' ')" == 4 ]]
