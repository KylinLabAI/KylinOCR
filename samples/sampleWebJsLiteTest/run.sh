#!/bin/sh
# Run the WASM (js-lite) consumer sample. No npm install is needed: the binding
# has no external dependency — it loads the Emscripten glue and the .wasm from
# --lib-dir. No build output is written to the repo.
set -eu
cd "$(dirname "$0")"
if ! command -v node >/dev/null 2>&1; then
  echo "sampleWebJsLiteTest: node is not on PATH. Install Node 22 and put it on PATH." >&2
  exit 2
fi
exec node main.js "$@"
