#!/usr/bin/env bash
# package.sh — build core/local and stage artifacts into dist/packages/.
#
#   ./scripts/package.sh
#
# Steps:
#   1. CMake configure + build of core/local (Shared core: cls/det/rec/ocr).
#   2. cmake --install stages libkylin_*.{dylib,so} into dist/packages/lib and
#      the public headers into dist/packages/include (install() rules in
#      core/local/CMakeLists.txt handle the layout).
#   3. Echo a summary of what was packaged.
#
# ONNX Runtime discovery:
#   - Set ONNXRUNTIME_LIBDIR / ONNXRUNTIME_INCLUDE_DIR, or
#   - Defaults to /usr/local (/usr/local/lib, /usr/local/include/onnxruntime).
#
# All paths are resolved relative to the repo root.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORE_SRC="$REPO_ROOT/core/local"
BUILD_DIR="${BUILD_DIR:-$REPO_ROOT/dist/build/core-local}"
PACKAGES_DIR="${PACKAGES_DIR:-$REPO_ROOT/dist/packages}"

ONNXRUNTIME_LIBDIR="${ONNXRUNTIME_LIBDIR:-/usr/local/lib}"
ONNXRUNTIME_INCLUDE_DIR="${ONNXRUNTIME_INCLUDE_DIR:-/usr/local/include/onnxruntime}"

echo "[package] repo root:    $REPO_ROOT"
echo "[package] core source:  $CORE_SRC"
echo "[package] build dir:    $BUILD_DIR"
echo "[package] packages dir: $PACKAGES_DIR"

# KylinMask discovery: pass any explicit SDK hints through to CMake as cache
# variables. CMakeLists reads ${KYLINMASK_ROOT} (NOT $ENV{KYLINMASK_ROOT}), so the
# env var must be forwarded as -D here — otherwise the lookup silently fails.
KYLINMASK_CMAKE_ARGS=()
if [ -n "${KYLINMASK_ROOT:-}" ]; then
  KYLINMASK_CMAKE_ARGS+=(-DKYLINMASK_ROOT="$KYLINMASK_ROOT")
fi
if [ -n "${KYLINMASK_LIBDIR:-}" ]; then
  KYLINMASK_CMAKE_ARGS+=(-DKYLINMASK_LIBDIR="$KYLINMASK_LIBDIR")
fi
if [ -n "${KYLINMASK_INCLUDE_DIR:-}" ]; then
  KYLINMASK_CMAKE_ARGS+=(-DKYLINMASK_INCLUDE_DIR="$KYLINMASK_INCLUDE_DIR")
fi
# On Apple Silicon, the SDKs (KylinMask/ONNX) ship arm64 slices; if the shell
# reports x86_64 (e.g. Rosetta) CMake would default to x86_64 and fail to link
# the arm64 SDK. Forward an explicit architecture when the caller sets it.
if [ -n "${CMAKE_OSX_ARCHITECTURES:-}" ]; then
  KYLINMASK_CMAKE_ARGS+=(-DCMAKE_OSX_ARCHITECTURES="$CMAKE_OSX_ARCHITECTURES")
fi

# 1) Configure + build.
echo "[package] Configuring CMake"
cmake -S "$CORE_SRC" -B "$BUILD_DIR" \
    -DCMAKE_BUILD_TYPE=Release \
    -DONNXRUNTIME_LIBDIR="$ONNXRUNTIME_LIBDIR" \
    -DONNXRUNTIME_INCLUDE_DIR="$ONNXRUNTIME_INCLUDE_DIR" \
    ${KYLINMASK_CMAKE_ARGS[@]+"${KYLINMASK_CMAKE_ARGS[@]}"}

echo "[package] Building"
cmake --build "$BUILD_DIR" --config Release

# 2) Stage into dist/packages/{lib,include}.
echo "[package] Staging artifacts into $PACKAGES_DIR"
rm -rf "$PACKAGES_DIR"
cmake --install "$BUILD_DIR" --prefix "$PACKAGES_DIR" --config Release

# 3) Summary.
echo
echo "[package] Summary"
echo "  libraries (dist/packages/lib):"
shopt -s nullglob
for lib in "$PACKAGES_DIR"/lib/libkylin_*; do
    [ -e "$lib" ] && echo "    $lib"
done
shopt -u nullglob
echo "  headers (dist/packages/include):"
shopt -s nullglob
for hdr in "$PACKAGES_DIR"/include/kylin/*/; do
    [ -d "$hdr" ] && echo "    $hdr"
done
shopt -u nullglob
echo "[package] Done."