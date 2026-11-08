#!/usr/bin/env sh
# Build and run the Go consumer sample. Build output goes to the temp tree
# (never into the repo).
set -eu
cd "$(dirname "$0")"
export CGO_ENABLED="${CGO_ENABLED:-1}"
out="${TMPDIR:-/tmp}/KylinOCR/go-sample"
mkdir -p "$out"
go build -o "$out/sampleWinGoTest" .
exec "$out/sampleWinGoTest" "$@"
