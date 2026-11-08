#!/usr/bin/env bash
# sync-assets.sh — stage runtime assets into the HarmonyOS sample.
#
#   models:   $KYLIN_E2E_MODELS (default: <repo>/core/local/models)
#                                                -> entry/src/main/resources/rawfile/models
#   fixtures: $KYLIN_E2E_FIXTURES                -> entry/src/main/resources/rawfile/fixtures
#   core .so: $KYLIN_STAGE_LIBS (default: <repo>/build/ohos-arm64/release/stage/lib)
#                                                -> entry/libs/arm64-v8a
#
# Both destinations are git-ignored: never commit models, fixtures or binaries.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"

MODELS_SRC="${KYLIN_E2E_MODELS:-$REPO_ROOT/core/local/models}"
FIXTURES_SRC="${KYLIN_E2E_FIXTURES:-}"
STAGE_LIBS="${KYLIN_STAGE_LIBS:-$REPO_ROOT/build/ohos-arm64/release/stage/lib}"

RAWFILE_DST="$HERE/entry/src/main/resources/rawfile"
LIBS_DST="$HERE/entry/libs/arm64-v8a"

if [ -z "$FIXTURES_SRC" ]; then
  echo "error: KYLIN_E2E_FIXTURES must point at the prepared .rgb fixture dir" >&2
  exit 2
fi
if [ ! -d "$FIXTURES_SRC" ]; then
  echo "error: fixture dir not found: $FIXTURES_SRC" >&2
  exit 2
fi
if [ ! -d "$MODELS_SRC" ]; then
  echo "error: model dir not found: $MODELS_SRC" >&2
  exit 2
fi

mkdir -p "$RAWFILE_DST/models" "$RAWFILE_DST/fixtures" "$LIBS_DST"

# Models: keep the cls/det/rec layout, drop prose that does not belong in a HAP.
cp -R "$MODELS_SRC/." "$RAWFILE_DST/models/"
find "$RAWFILE_DST/models" -name 'README.md' -delete

# Fixtures: .rgb is mandatory; .txt labels are optional (not scored by ArkTS).
for name in upright det line page page_cw180 mri; do
  src="$FIXTURES_SRC/$name.rgb"
  if [ ! -f "$src" ]; then
    echo "error: missing fixture $src" >&2
    exit 3
  fi
  cp "$src" "$RAWFILE_DST/fixtures/$name.rgb"
done
find "$FIXTURES_SRC" -maxdepth 1 -name '*.txt' -exec cp {} "$RAWFILE_DST/fixtures/" \;

# Staged shared libraries: the core slices (artifact sha256 + future direct
# linkage) plus their runtime dependencies (ORT and KylinMask), which must sit
# next to the NAPI .so inside the HAP.
staged=0
for name in libkylin_ocr.so libkylin_cls.so libkylin_det.so libkylin_rec.so \
            libonnxruntime.so libkylinmask.so; do
  if [ -f "$STAGE_LIBS/$name" ]; then
    cp "$STAGE_LIBS/$name" "$LIBS_DST/$name"
    staged=$((staged + 1))
  fi
done
if [ "$staged" -eq 0 ]; then
  echo "warning: no staged core .so found in $STAGE_LIBS" >&2
  echo "         entry/libs/arm64-v8a is left without libkylin_*.so" >&2
fi

echo "assets staged:"
echo "  models   -> $RAWFILE_DST/models"
echo "  fixtures -> $RAWFILE_DST/fixtures"
echo "  libs     -> $LIBS_DST ($staged core slices)"
