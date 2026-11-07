#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
if [ ! -f ".dart_tool/package_config.json" ]; then
  dart pub get --offline >/dev/null 2>&1 || dart pub get >/dev/null
fi
exec dart run bin/main.dart "$@"
