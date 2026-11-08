#!/usr/bin/env bash
# sampleOhosArktsTest — build | test the ArkTS-on-HarmonyOS E2E sample.
#
#   ./run.sh build   # stage assets and assemble the HAP
#   ./run.sh test    # install, run the Hypium suite and pull its report
#
# Invoked only by `scripts/build.py` (build → test), never directly in CI YAML.
#
# Env:
#   KYLIN_CORE_DIR      staged ohos-arm64 core (include/kylin/**, lib/*.so)
#   KYLIN_E2E_MODELS    model root (default ../../core/local/models)
#   KYLIN_E2E_FIXTURES  derived .rgb fixtures
#   KYLIN_REPORT_DIR    where test mode copies arkts.json (required for `test`)
#   HVIGORW             hvigorw executable (default: hvigorw from PATH)
#   KYLIN_E2E_DEVICE    hdc target id (default: the only attached device)
set -euo pipefail
cd "$(dirname "$0")"

MODE="${1:-}"
case "$MODE" in
  build|test) ;;
  *) echo "usage: $0 build|test" >&2; exit 2 ;;
esac

HVIGORW="${HVIGORW:-hvigorw}"
CORE="${KYLIN_CORE_DIR:-../../build/ohos-arm64/release/stage}"
MODELS="${KYLIN_E2E_MODELS:-../../core/local/models}"
FIXTURES="${KYLIN_E2E_FIXTURES:-../../build/e2e-fixtures}"
BUNDLE="com.kylinlab.kylinocrsample"
HAP="entry/build/default/outputs/default/entry-default-signed.hap"

for dir in "$CORE" "$MODELS" "$FIXTURES"; do
  if [ ! -d "$dir" ]; then
    echo "run.sh: missing $dir — set KYLIN_CORE_DIR / KYLIN_E2E_MODELS / KYLIN_E2E_FIXTURES" >&2
    exit 1
  fi
done

# sync-assets.sh owns the copy rules (models/fixtures into rawfile, the staged
# .so files into entry/libs); run.sh only supplies the paths.
KYLIN_E2E_MODELS="$MODELS" \
KYLIN_E2E_FIXTURES="$FIXTURES" \
KYLIN_STAGE_LIBS="$CORE/lib" \
  ./sync-assets.sh

if [ "$MODE" = "build" ]; then
  "$HVIGORW" --mode module -p product=default assembleHap
  exit 0
fi

if [ -z "${KYLIN_REPORT_DIR:-}" ]; then
  echo "run.sh: KYLIN_REPORT_DIR is required for test mode" >&2
  exit 1
fi

TARGET_ARGS=()
if [ -n "${KYLIN_E2E_DEVICE:-}" ]; then
  TARGET_ARGS=(-t "$KYLIN_E2E_DEVICE")
fi

hdc install -r "$HAP"
# Hypium runs the ohosTest module; the suite writes its capture into the app's
# own files dir, which is the only path `hdc file recv` can read without root.
set +e
hdc shell aa test -b "$BUNDLE" -m entry_test -s unittest OpenHarmonyTestRunner \
  -s timeout 300000
STATUS=$?
set -e

mkdir -p "$KYLIN_REPORT_DIR"
hdc file recv \
  "/data/app/el2/100/base/$BUNDLE/haps/entry/files/kylinocr-e2e/arkts.json" \
  "$KYLIN_REPORT_DIR/arkts.json"
echo "run.sh: report copied to $KYLIN_REPORT_DIR/arkts.json (suite exit $STATUS)"
exit 0
