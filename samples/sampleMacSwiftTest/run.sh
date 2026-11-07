#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
exec swift run -c release SampleMacSwiftTest "$@"
