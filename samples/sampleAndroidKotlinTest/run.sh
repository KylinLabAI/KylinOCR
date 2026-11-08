#!/usr/bin/env bash
# sampleAndroidKotlinTest — build | test the Kotlin-on-Android E2E sample.
#
#   ./run.sh build   # assemble the debug APK (thin binding + app)
#   ./run.sh test    # run the instrumented suite and pull its report
#
# Invoked only by `scripts/build.py` (build → test), never directly in CI YAML.
#
# Env:
#   KYLIN_CORE_DIR          staged android-arm64 core (include/kylin/**, lib/*.so)
#   KYLIN_ORT_DIR           onnxruntime-android root (headers/ + jni/arm64-v8a/)
#   KYLIN_KYLINMASK_DIR     kylinmask android SDK (include/ + lib/arm64-v8a/)
#   KYLIN_E2E_MODELS        model root  (default ../../core/local/models)
#   KYLIN_E2E_FIXTURES      derived .rgb fixtures
#   KYLIN_REPORT_DIR        where test mode copies kotlin.json (required for `test`)
#   GRADLE                  gradle executable (default: gradle from PATH)
set -euo pipefail
cd "$(dirname "$0")"

MODE="${1:-}"
case "$MODE" in
  build|test) ;;
  *) echo "usage: $0 build|test" >&2; exit 2 ;;
esac

GRADLE="${GRADLE:-gradle}"
CORE="${KYLIN_CORE_DIR:-../../build/android-arm64/release/stage}"
MODELS="${KYLIN_E2E_MODELS:-../../core/local/models}"
FIXTURES="${KYLIN_E2E_FIXTURES:-../../build/e2e-fixtures}"
PKG="tech.kylinlab.kylin.ocr.sample"

for dir in "$CORE" "$MODELS" "$FIXTURES"; do
  if [ ! -d "$dir" ]; then
    echo "run.sh: missing $dir — set KYLIN_CORE_DIR / KYLIN_E2E_MODELS / KYLIN_E2E_FIXTURES" >&2
    exit 1
  fi
done

ARGS=(
  "-Pkylin.core.dir=$(cd "$CORE" && pwd)"
  "-Pkylin.e2e.models=$(cd "$MODELS" && pwd)"
  "-Pkylin.e2e.fixtures=$(cd "$FIXTURES" && pwd)"
)
if [ -n "${KYLIN_ORT_DIR:-}" ]; then
  ARGS+=("-Pkylin.ort.dir=$(cd "$KYLIN_ORT_DIR" && pwd)")
fi
if [ -n "${KYLIN_KYLINMASK_DIR:-}" ]; then
  ARGS+=("-Pkylin.kylinmask.dir=$(cd "$KYLIN_KYLINMASK_DIR" && pwd)")
fi

if [ "$MODE" = "build" ]; then
  "$GRADLE" :app:assembleDebug "${ARGS[@]}"
  exit 0
fi

if [ -z "${KYLIN_REPORT_DIR:-}" ]; then
  echo "run.sh: KYLIN_REPORT_DIR is required for test mode" >&2
  exit 1
fi

# A failing assertion still writes the capture, so the exit code is not the
# verdict here — build.py grades the JSON (same contract as the desktop path).
set +e
"$GRADLE" :app:connectedDebugAndroidTest "${ARGS[@]}"
set -e

mkdir -p "$KYLIN_REPORT_DIR"
adb exec-out run-as "$PKG" cat files/kylinocr-e2e/kotlin.json > "$KYLIN_REPORT_DIR/kotlin.json"
echo "run.sh: report copied to $KYLIN_REPORT_DIR/kotlin.json"
