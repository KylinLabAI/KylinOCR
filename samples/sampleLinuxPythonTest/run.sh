#!/bin/sh
# sampleLinuxPythonTest runner — thin entry point over sampleMacPythonTest.
exec python3 "$(dirname "$0")/main.py" "$@"
