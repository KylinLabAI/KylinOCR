#!/usr/bin/env bash
# sampleIosSwiftTest — build | test the iOS E2E sample.
#
#   ./run.sh build   # generate the Xcode project and compile against the staged core
#   ./run.sh test    # run the XCTest suite and copy its report into KYLIN_REPORT_DIR
#
# Invoked only by `scripts/build.py` (build → test), never directly in CI YAML.
#
# Env (all optional, defaults are the standard build.py stage):
#   KYLIN_CORE_DIR         staged iOS core (include/kylin/**, lib/*.a, lib/onnxruntime.framework)
#   KYLIN_E2E_MODELS       model root  (cls/ det/ rec/)
#   KYLIN_E2E_FIXTURES     derived .rgb fixtures
#   KYLIN_REPORT_DIR       where test mode copies swift.json (required for `test`)
#   KYLIN_E2E_DESTINATION  xcodebuild destination (default: generic/platform=iOS, a device)
#   KYLIN_E2E_DEVICE       device UDID (required by `test` on a device)
set -euo pipefail
cd "$(dirname "$0")"

MODE="${1:-}"
case "$MODE" in
  build|test) ;;
  *) echo "usage: $0 build|test" >&2; exit 2 ;;
esac

CORE="${KYLIN_CORE_DIR:-../../build/ios-arm64/release/stage}"
MODELS="${KYLIN_E2E_MODELS:-../../core/local/models}"
FIXTURES="${KYLIN_E2E_FIXTURES:-../../build/e2e-fixtures}"
ORT_DIR="${KYLIN_ORT_DIR:-$CORE/lib}"
SCHEME="SampleIosSwiftTest"
BUNDLE_ID="com.kylinlab.SampleIosSwiftTest"
DEST="${KYLIN_E2E_DESTINATION:-generic/platform=iOS}"
DEVICE="${KYLIN_E2E_DEVICE:-}"

for dir in "$CORE" "$MODELS" "$FIXTURES"; do
  if [ ! -d "$dir" ]; then
    echo "run.sh: missing $dir — set KYLIN_CORE_DIR / KYLIN_E2E_MODELS / KYLIN_E2E_FIXTURES" >&2
    exit 1
  fi
done

# project.yml links the DEVICE ios-arm64 static core, so a simulator-only
# destination can only work against a simulator-slice stage. Refuse the
# mismatch up front instead of letting ld report a wrong-architecture archive.
SIMULATOR=0
case "$DEST" in
  *Simulator*) SIMULATOR=1 ;;
esac
if [ "$SIMULATOR" = 1 ] &&
   ! xcrun otool -l "$CORE/lib/libkylin_ocr.a" 2>/dev/null | grep 'platform IOS_SIMULATOR' >/dev/null; then
  echo "run.sh: destination '$DEST' is an iOS Simulator, but KYLIN_CORE_DIR='$CORE'" >&2
  echo "  holds the device slice (lib/libkylin_ocr.a has no IOS_SIMULATOR build)." >&2
  echo "  Point KYLIN_CORE_DIR at a simulator-slice stage — lib/libkylin_*.a built" >&2
  echo "  for the simulator plus its lib/onnxruntime.framework (and KYLIN_ORT_DIR at" >&2
  echo "  the same framework) — or use the default generic/platform=iOS device." >&2
  exit 1
fi

command -v xcodegen >/dev/null 2>&1 || { echo "run.sh: xcodegen is required (brew install xcodegen)" >&2; exit 1; }
xcodegen generate --quiet

SETTINGS=(
  "KYLIN_CORE_DIR=$CORE"
  "KYLIN_ORT_DIR=$ORT_DIR"
  "KYLIN_E2E_MODELS=$MODELS"
  "KYLIN_E2E_FIXTURES=$FIXTURES"
)

if [ "$MODE" = "build" ]; then
  # An unsigned build still compiles and links the device slice, which is what
  # `build` mode verifies.
  xcodebuild build -scheme "$SCHEME" -destination "$DEST" \
    "${SETTINGS[@]}" CODE_SIGNING_ALLOWED=NO
  exit 0
fi

if [ -z "${KYLIN_REPORT_DIR:-}" ]; then
  echo "run.sh: KYLIN_REPORT_DIR is required for test mode" >&2
  exit 1
fi

if [ "$SIMULATOR" = 1 ]; then
  TEST_DEST="$DEST"
  # A simulator never needs a signing identity.
  xcodebuild test -scheme "$SCHEME" -destination "$TEST_DEST" \
    "${SETTINGS[@]}" CODE_SIGNING_ALLOWED=NO
else
  if [ -z "$DEVICE" ]; then
    echo "run.sh: test mode on a device needs KYLIN_E2E_DEVICE=<device UDID>;" >&2
    echo "  a generic/platform=iOS destination builds but cannot run XCTest." >&2
    exit 1
  fi
  # A device test must be signed and installed; the caller supplies the team /
  # identity through their normal Xcode setup.
  xcodebuild test -scheme "$SCHEME" -destination "platform=iOS,id=$DEVICE" \
    "${SETTINGS[@]}"
fi

# The suite writes Documents/kylinocr-e2e/swift.json (E2EReport). Pull it with
# the mechanism that matches the destination actually used.
mkdir -p "$KYLIN_REPORT_DIR"
if [ "$SIMULATOR" = 1 ]; then
  CONTAINER="$(xcrun simctl get_app_container booted "$BUNDLE_ID" data)"
  REPORT_SRC="$CONTAINER/Documents/kylinocr-e2e/swift.json"
  if [ ! -f "$REPORT_SRC" ]; then
    echo "run.sh: the XCTest suite left no report at $REPORT_SRC" >&2
    exit 1
  fi
  cp "$REPORT_SRC" "$KYLIN_REPORT_DIR/swift.json"
else
  # App data containers are addressed by bundle id; `--destination` is a local
  # directory and keeps the source file name.
  xcrun devicectl device copy from \
    --device "$DEVICE" \
    --domain-type appDataContainer \
    --domain-identifier "$BUNDLE_ID" \
    --source "Documents/kylinocr-e2e/swift.json" \
    --destination "$KYLIN_REPORT_DIR"
  if [ ! -f "$KYLIN_REPORT_DIR/swift.json" ]; then
    echo "run.sh: devicectl copied no report to $KYLIN_REPORT_DIR/swift.json" >&2
    exit 1
  fi
fi
echo "run.sh: report copied to $KYLIN_REPORT_DIR/swift.json"
