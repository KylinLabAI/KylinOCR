#!/bin/sh
# Build and run the Rust consumer sample. Build output goes to the temp tree
# (never into the repo) unless the caller already points CARGO_TARGET_DIR.
set -eu
cd "$(dirname "$0")"
: "${CARGO_TARGET_DIR:=${TMPDIR:-/tmp}/KylinOCR/cargo-target}"
export CARGO_TARGET_DIR
cargo build --release --offline
exec "$CARGO_TARGET_DIR/release/sampleWinRustTest" "$@"
