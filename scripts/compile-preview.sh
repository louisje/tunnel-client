#!/usr/bin/env bash
set -Eeuo pipefail
test "$#" = 3 || { echo "Usage: compile-preview.sh VERSION COMMIT OUTPUT_BINARY" >&2; exit 2; }
version=$1
source=$2
output=$3
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+-preview\.[0-9]+$ && "$source" =~ ^[0-9a-f]{40}$ ]] || exit 2
test ! -e "$output" || { echo "Output exists" >&2; exit 1; }
test "$(go env GOOS)/$(go env GOARCH)" = linux/arm64 || { echo "Linux ARM64 host required" >&2; exit 1; }
export GOWORK=off GOFLAGS= GOENV=off
go mod verify
go build -mod=readonly -p=1 -trimpath -buildvcs=false -ldflags "-X github.com/openai/tunnel-client/pkg/version.semanticVersion=$version -X github.com/openai/tunnel-client/pkg/version.GitSHA=$source" -o "$output" ./cmd/client
actual=$("$output" --version)
[[ "$actual" == "$version+$source"* ]] || { echo "Version mismatch: $actual" >&2; exit 1; }
