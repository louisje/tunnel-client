#!/usr/bin/env bash
set -euo pipefail
tag=$1
upstream=$2
releases=$3
nonstable=${4:-}
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
if grep -Fxq "$tag" <<< "$nonstable"; then
  echo "Existing draft or prerelease requires manual inspection" >&2
  exit 1
fi
merge=false
publish=true
source_sha=
if git merge-base --is-ancestor "$upstream" HEAD; then
  [[ "$(tr -d '\r\n' < pkg/version/VERSION)" == "${tag#v}" ]] || { echo "Merged version mismatch" >&2; exit 1; }
else
  merge=true
fi
remote_tag=$(git ls-remote --refs origin "refs/tags/$tag")
if [[ -n "$remote_tag" ]]; then
  git fetch --no-tags origin "refs/tags/$tag"
  source_sha=$(git rev-parse 'FETCH_HEAD^{commit}')
  [[ "$merge" == false ]] && git merge-base --is-ancestor "$source_sha" HEAD && git merge-base --is-ancestor "$upstream" "$source_sha" || { echo "Existing tag has incompatible ancestry" >&2; exit 1; }
  [[ "$(git show "$source_sha:pkg/version/VERSION" | tr -d '\r\n')" == "${tag#v}" ]] || { echo "Tagged version mismatch" >&2; exit 1; }
fi
if grep -Fxq "$tag" <<< "$releases"; then
  [[ -n "$source_sha" ]] || { echo "Release exists without compatible tag" >&2; exit 1; }
  publish=false
fi
printf 'merge=%s\npublish=%s\nsource=%s\n' "$merge" "$publish" "$source_sha"
