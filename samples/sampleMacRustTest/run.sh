#!/bin/sh
# sampleMacRustTest — the Rust language-primary cell (plan §4.3 L2 / §4.4).
#
# `sampleWinRustTest` is the single Rust implementation; its runner resolves the
# core at run time and is platform-agnostic. This directory is the macOS entry
# point the plan names, delegating rather than duplicating the case logic.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec sh "$here/../sampleWinRustTest/run.sh" "$@"
