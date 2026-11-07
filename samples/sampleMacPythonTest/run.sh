#!/bin/sh
# sampleMacPythonTest runner — forwards every CLI argument to main.py.
exec python3 "$(dirname "$0")/main.py" "$@"
