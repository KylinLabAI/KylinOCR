#!/bin/sh
# Run the Node.js consumer sample. koffi belongs to wrappers/node and the
# sample requires that wrapper, so Node resolves it from wrappers/node_modules.
# No NODE_PATH or other module-location export is needed; no build output is
# written to the repo.
set -eu
cd "$(dirname "$0")"
if ! node -e "require.resolve('koffi', { paths: [require('path').resolve('../../wrappers/node')] })" >/dev/null 2>&1; then
  echo "sampleWinNodeTest: koffi is missing. Run \`npm install --prefix wrappers/node koffi\`." >&2
  exit 2
fi
exec node main.js "$@"
