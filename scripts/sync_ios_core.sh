#!/bin/bash
# sync_ios_core.sh — Sync SanCaskOcrCore.swift from core/native/ios/ to the
# iOS plugin's Classes/ directory.
#
# CocoaPods cannot include source files outside the pod's root directory:
# Dir.glob("**/*") does not follow symlinked directories, so the podspec
# cannot reference ../../core/native/ios/ via a relative path or symlink.
#
# This script copies the core OCR file into Classes/ so that the podspec's
# source_files = 'Classes/**/*.swift' picks it up.
#
# Called from two places (both needed):
#   1. ios/Podfile         — before pod install (ensures file exists in Pods.xcodeproj)
#   2. podspec script_phase — before every compile (ensures file is always latest)
#
# The copied file is gitignored — always edit core/native/ios/SanCaskOcrCore.swift.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ENGINE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

SRC="$ENGINE_ROOT/core/native/ios/SanCaskOcrCore.swift"
DST="$ENGINE_ROOT/wrappers/dart/ios/Classes/SanCaskOcrCore.swift"

if [ ! -f "$SRC" ]; then
  echo "warning: Source not found: $SRC"
  exit 0
fi

cp "$SRC" "$DST"
echo "Synced SanCaskOcrCore.swift -> wrappers/dart/ios/Classes/"
