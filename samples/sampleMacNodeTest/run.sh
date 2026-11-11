#!/bin/sh
# sampleMacNodeTest — the macOS platform-primary cell (plan §4.3 P2).
#
# The case set is implemented ONCE per language; `sampleWinNodeTest` is that
# implementation for Node and is platform-agnostic (it resolves the native core
# through `process.platform`). This directory exists so the plan's platform cell
# has its own named entry point, and it delegates instead of duplicating 700
# lines of case logic (TODO-007: thin consumer).
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec sh "$here/../sampleWinNodeTest/run.sh" "$@"
