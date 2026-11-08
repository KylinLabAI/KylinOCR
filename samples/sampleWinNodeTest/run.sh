#!/bin/sh
# Run the Node.js consumer sample. ONE koffi install serves both the wrapper and
# this sample: Node resolves `require('koffi')` upward from either directory, so
# install it once at the REPO ROOT (`npm install koffi` there) and both resolve
# it. An out-of-tree install works too via NODE_PATH. No build output is written
# to the repo.
set -eu
cd "$(dirname "$0")"
if ! node -e "require('koffi')" >/dev/null 2>&1; then
  echo "sampleWinNodeTest: koffi is not installed. Run \`npm install\` in the REPO ROOT or set NODE_PATH." >&2
  exit 2
fi
exec node main.js "$@"
