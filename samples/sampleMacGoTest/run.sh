#!/bin/sh
# sampleMacGoTest — the Go language-primary cell on macOS (plan §4.4).
#
# `sampleWinGoTest` is the single Go implementation (cgo binding, runtime core
# lookup) and is platform-agnostic. This is the plan's macOS entry point,
# delegating rather than duplicating the case logic.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec sh "$here/../sampleWinGoTest/run.sh" "$@"
