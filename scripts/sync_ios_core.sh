#!/bin/bash
# sync_ios_core.sh — Sync KylinOcrCore.swift from core/native/ios/ to the
# iOS plugin's Classes/ directory.
#
# CocoaPods cannot include source files outside the pod's root directory:
# Dir.glob("**/*") does not follow symlinked directories, so the podspec
# cannot reference ../../core/native/ios/ via a relative path or symlink.
#
# This script copies the core OCR file into Classes/ so that the podspec's
# source_files = 'Classes/**/*.swift' picks it up.
#
# Called from:
#   1. wrappers/dart/ios/kylin_ocr.podspec `script_phase` — before every
#      compile, so Classes/ always matches core/native/ios/
#   2. optionally, an app Podfile before `pod install`
#
# The copied file is gitignored — always edit core/native/ios/KylinOcrCore.swift.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ENGINE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

SRC="$ENGINE_ROOT/core/native/ios/KylinOcrCore.swift"
DST="$ENGINE_ROOT/wrappers/dart/ios/Classes/KylinOcrCore.swift"

if [ ! -f "$SRC" ]; then
  echo "warning: Source not found: $SRC"
  exit 0
fi

cp "$SRC" "$DST"
echo "Synced KylinOcrCore.swift -> wrappers/dart/ios/Classes/"
