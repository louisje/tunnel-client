#!/usr/bin/env bash
set -euo pipefail
source_sha=${1:-HEAD}
git fetch origin master
git merge-base --is-ancestor origin/master "$source_sha" || { echo "Master advanced; retry merge" >&2; exit 1; }
if git diff --quiet origin/master "$source_sha" -- .github/workflows/; then
  git push origin "$source_sha:refs/heads/master"
else
  if [[ -z "${UPSTREAM_SYNC_TOKEN:-}" ]]; then
    echo "::error::Workflow changes require UPSTREAM_SYNC_TOKEN or a manually reviewed push."
    exit 1
  fi
  # Override checkout's persisted header only for this invocation.
  auth=$(printf 'x-access-token:%s' "$UPSTREAM_SYNC_TOKEN" | base64 | tr -d '\r\n')
  echo "::add-mask::$auth"
  GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader GIT_CONFIG_VALUE_0= \
    GIT_CONFIG_KEY_1=http.https://github.com/.extraheader GIT_CONFIG_VALUE_1="AUTHORIZATION: basic $auth" \
    git push https://github.com/louisje/tunnel-client.git "$source_sha:refs/heads/master"
fi
