# Preview operations

This procedure exercises a local, disposable environment. It does not change
the installed service, its profile, or a hosted control plane. Production
remains NO-GO.

## Prepare

Use the reviewed source commits and clean artifacts described in
[Preview readiness](preview-release-readiness.md). Verify each artifact with
its project's check-preview-readiness.sh, then stage it into a new directory
with the existing stage scripts. Keep the previous version in its own directory.
The Toolkit staging command needs Node.js 22.19 or newer, native build tools
and an npm cache containing the locked dependencies.

## Run and diagnose

Run from the Tunnel checkout with paths to the staged binaries and Toolkit
bootstrap files.

    python3 -B scripts/preview-ops-smoke.py \
      --current-tunnel NEW_TUNNEL_DIR/tunnel-client-linux-arm64 \
      --current-toolkit NEW_TOOLKIT_DIR/package/bootstrap.cjs \
      --previous-tunnel OLD_TUNNEL_DIR/tunnel-client-linux-arm64 \
      --previous-toolkit OLD_TOOLKIT_DIR/package/bootstrap.cjs

The command generates a temporary profile and private runtime directories,
starts the Go local proxy on loopback, checks its readiness URL, initializes
MCP, lists tools and executes a harmless command. It stops its own process
and repeats for the previous, current and previous pairs. A nonzero exit
indicates failure. The JSON result records each completed check. On startup
failure the exception includes the local proxy log tail.

## Limits and rollback

The previous pair is selected by starting a new isolated process with its
original paths. The test does not migrate active executions or validate a
hosted tunnel, system service, or production profile. Toolkit preview.3 was
verified against a historical checksum; clean-commit provenance was unavailable.
Activation and operational rollback of a real service require separate approval.
See [P12.6 evidence](evidence/p12-6/SHA256SUMS).
