#!/usr/bin/env bash
# sampleAndroidDartTest — build | test the Flutter-on-Android E2E sample.
#
#   ./run.sh build   # stage models/fixtures and compile the debug APK
#   ./run.sh test    # run integration_test on the device and pull the report
#
# Invoked only by `scripts/build.py` (build → test), never directly in CI YAML.
#
# Env:
#   KYLIN_E2E_MODELS    model root   (default ../../core/local/models)
#   KYLIN_E2E_FIXTURES  fixture root (default ../../build/e2e-fixtures)
#   KYLIN_CORE_DIR      staged android-arm64 core (include/kylin/**, lib/libkylin_*.so)
#   KYLIN_ORT_DIR       onnxruntime-android root (headers/ + jni/arm64-v8a/)
#   KYLIN_E2E_LIB_DIR   on-device dir holding libkylin_*.so (optional)
#   KYLIN_E2E_DEVICE    device id (default: the only attached device)
#   KYLIN_REPORT_DIR    where test mode copies dart.json (required for `test`)
#   FLUTTER             flutter executable (default: flutter from PATH)
set -euo pipefail
cd "$(dirname "$0")"

MODE="${1:-}"
case "$MODE" in
  build|test) ;;
  *) echo "usage: $0 build|test" >&2; exit 2 ;;
esac

FLUTTER="${FLUTTER:-flutter}"
MODELS="${KYLIN_E2E_MODELS:-../../core/local/models}"
FIXTURES="${KYLIN_E2E_FIXTURES:-../../build/e2e-fixtures}"
CORE="${KYLIN_CORE_DIR:-../../build/android-arm64/release/stage}"
ORT="${KYLIN_ORT_DIR:-}"
DEVICE="${KYLIN_E2E_DEVICE:-}"
PKG="tech.kylinlab.sample_android_dart_test"

REPO_ROOT="$(cd ../.. && pwd)"
KYLINMASK_ARCHIVE="$REPO_ROOT/vendor/kylinmask/lib/android-arm64/libkylinmask.a"
JNI_LIBS_DIR="android/app/src/main/jniLibs/arm64-v8a"
GRADLE_PROPERTIES="android/gradle.properties"

for dir in "$MODELS" "$FIXTURES" "$CORE"; do
  if [ ! -d "$dir" ]; then
    echo "run.sh: missing $dir — set KYLIN_E2E_MODELS / KYLIN_E2E_FIXTURES / KYLIN_CORE_DIR" >&2
    exit 1
  fi
done

# The plugin's CMake hard-fails without these two, so fail here first with a
# message that names the exact missing input instead of a CMake trace.
if [ -z "$ORT" ] || [ ! -d "$ORT" ]; then
  echo "run.sh: KYLIN_ORT_DIR is not set or is not a directory — the wrapper's" >&2
  echo "  CMake needs the extracted onnxruntime-android root (headers/ + jni/arm64-v8a/)." >&2
  exit 1
fi
if [ ! -f "$ORT/jni/arm64-v8a/libonnxruntime.so" ]; then
  echo "run.sh: missing $ORT/jni/arm64-v8a/libonnxruntime.so" >&2
  exit 1
fi
if [ ! -f "$KYLINMASK_ARCHIVE" ]; then
  echo "run.sh: missing $KYLINMASK_ARCHIVE" >&2
  echo "  the wrapper's CMake links that static archive; run scripts/pull-kylinmask.py" >&2
  echo "  to materialize the gitignored vendor/kylinmask tree." >&2
  exit 1
fi

# The Dart binding is pure dart:ffi and opens these by bare name, so all of
# them must be in the APK's lib/arm64-v8a/ (bionic's loader only searches there).
CORE_LIBS=(libkylin_ocr.so libkylin_det.so libkylin_rec.so libkylin_cls.so)
MISSING_LIBS=()
for lib in "${CORE_LIBS[@]}"; do
  [ -f "$CORE/lib/$lib" ] || MISSING_LIBS+=("$CORE/lib/$lib")
done
if [ ${#MISSING_LIBS[@]} -gt 0 ]; then
  echo "run.sh: staged core is incomplete — missing:" >&2
  printf '  %s\n' "${MISSING_LIBS[@]}" >&2
  echo "  point KYLIN_CORE_DIR at an android-arm64 stage (include/kylin/** + lib/libkylin_*.so)." >&2
  exit 1
fi

# Assets are git-ignored and staged on every invocation: the same models the
# desktop samples use, never a copied-in binary.
mkdir -p assets/models assets/fixtures
cp -R "$MODELS"/. assets/models/
cp -R "$FIXTURES"/. assets/fixtures/

# The plugin reads its ONNX Runtime path from a project property; `flutter build`
# does not forward -P flags, so write it into android/gradle.properties (a
# generated, gitignored file).
cat > "$GRADLE_PROPERTIES" <<EOF
org.gradle.jvmargs=-Xmx8G -XX:MaxMetaspaceSize=4G -XX:ReservedCodeCacheSize=512m -XX:+HeapDumpOnOutOfMemoryError
android.useAndroidX=true
android.newDsl=false
android.builtInKotlin=false
kylin.onnxruntime.dir=$(cd "$ORT" && pwd)
EOF

# Stage the prebuilt core into the app's default jniLibs tree (gitignored) so
# the FFI loader finds libkylin_*.so inside the APK. Never copy into source.
# libonnxruntime.so is staged next to them because the core's DT_NEEDED names it
# and CMake IMPORTED shared libraries are not packaged by AGP.
rm -rf "$JNI_LIBS_DIR"
mkdir -p "$JNI_LIBS_DIR"
cp -f "$CORE"/lib/libkylin_*.so "$JNI_LIBS_DIR"/
cp -f "$ORT/jni/arm64-v8a/libonnxruntime.so" "$JNI_LIBS_DIR"/

"$FLUTTER" pub get

if [ "$MODE" = "build" ]; then
  "$FLUTTER" build apk --debug --target lib/main.dart
  exit 0
fi

if [ -z "${KYLIN_REPORT_DIR:-}" ]; then
  echo "run.sh: KYLIN_REPORT_DIR is required for test mode" >&2
  exit 1
fi

TEST_ARGS=(test integration_test)
if [ -n "$DEVICE" ]; then
  TEST_ARGS+=(-d "$DEVICE")
fi
if [ -n "${KYLIN_E2E_LIB_DIR:-}" ]; then
  TEST_ARGS+=("--dart-define=KYLIN_E2E_LIB_DIR=${KYLIN_E2E_LIB_DIR}")
fi
# The integration test prints the device-side report path as
# "KylinOCR E2E report: <path>"; a non-zero exit still leaves a gradeable capture.
# The log is a runtime artifact, so it lives in the temp dir, never in the repo.
LOG_FILE="$(mktemp "${TMPDIR:-/tmp}/kylinocr-dart-e2e.XXXXXX")"
set +e
"$FLUTTER" "${TEST_ARGS[@]}" 2>&1 | tee "$LOG_FILE"
STATUS=${PIPESTATUS[0]}
set -e

REPORT_PATH="$(sed -n 's/^.*KylinOCR E2E report: //p' "$LOG_FILE" | tail -n 1)"
rm -f "$LOG_FILE"
if [ -z "$REPORT_PATH" ]; then
  echo "run.sh: the integration test did not print a report path" >&2
  exit "${STATUS:-1}"
fi

mkdir -p "$KYLIN_REPORT_DIR"
# `run-as` reads the app-private cache without root; the path is the one the
# app printed, so a rename in the sample cannot silently point at a stale file.
adb exec-out run-as "$PKG" cat "$REPORT_PATH" > "$KYLIN_REPORT_DIR/dart.json"
echo "run.sh: report copied to $KYLIN_REPORT_DIR/dart.json"
exit 0
