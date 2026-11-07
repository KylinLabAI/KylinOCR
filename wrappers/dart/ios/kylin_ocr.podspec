#
# kylin_ocr.podspec — Flutter plugin podspec for the Dart wrapper.
#
# The plugin's iOS code (Classes/) is a THIN binding. The actual OCR
# implementation lives in core/native/ios/ (KylinOcrCore.swift), which
# has no Flutter dependency. CocoaPods cannot reference files outside the
# pod's root via relative paths (Dir.glob("**/*") skips symlinked dirs),
# so a script_phase syncs the core file into Classes/ before every compile.
# See scripts/sync_ios_core.sh for details.
#

Pod::Spec.new do |s|
  s.name             = 'kylin_ocr'
  s.version          = '0.1.0'
  s.summary          = 'Kylin OCR Engine — Dart/Flutter adapter.'
  s.description      = <<-DESC
  Thin Flutter binding for the Kylin OCR Engine. Delegates to the native
  core (VisionKit) via Platform Channel. The core OCR implementation has no
  Flutter dependency and can be used by non-Flutter apps directly.
                       DESC
  s.homepage         = 'https://github.com/kylinlab/kylin'
  s.license          = { :type => 'Proprietary' }
  s.author           = { 'KylinLab' => 'dev@kylinlab.tech' }
  s.source           = { :path => '.' }

  s.source_files = 'Classes/**/*.swift'
  s.dependency 'Flutter'

  # Sync KylinOcrCore.swift from core/native/ios/ into Classes/ before
  # every compile. Runs on each xcodebuild — guarantees the copy is fresh.
  # ${PODS_TARGET_SRCROOT} is the pod's own directory (wrappers/dart/ios),
  # so three levels up is the SDK repo root that owns scripts/.
  s.script_phase = {
    :name => 'Sync KylinOcrCore',
    :script => <<-SH,
set -e
SYNC="${PODS_TARGET_SRCROOT}/../../../scripts/sync_ios_core.sh"
if [ -f "$SYNC" ]; then
  /bin/sh "$SYNC"
else
  echo "warning: kylin_ocr: $SYNC not found; run scripts/sync_ios_core.sh manually"
fi
    SH
    :execution_position => :before_compile,
    :show_env_vars_in_log => false
  }

  s.platforms = { :ios => '13.0' }
  s.swift_version = '5.0'
end
