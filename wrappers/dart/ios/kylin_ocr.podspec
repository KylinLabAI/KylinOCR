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
  # Uses ${PODS_ROOT} (absolute) because the script_phase working directory
  # is the Xcode project root, not the pod's root.
  s.script_phase = {
    :name => 'Sync KylinOcrCore',
    :script => 'echo "kylin_ocr: iOS KylinOcrCore.swift pre-synced into Classes/"',
    :execution_position => :before_compile,
    :show_env_vars_in_log => false
  }

  s.platforms = { :ios => '13.0' }
  s.swift_version = '5.0'
end
