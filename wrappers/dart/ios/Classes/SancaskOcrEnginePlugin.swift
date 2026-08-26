import Flutter
import UIKit

/// SancaskOcrEnginePlugin — THIN Flutter binding for iOS.
///
/// This plugin is the only piece that knows about Flutter. It registers
/// the `ocr/system` MethodChannel and delegates all OCR work to
/// [SanCaskOcrCore] (in core/native/ios/), which has no Flutter dependency.
///
/// Architecture:
/// ```
///   Dart (OcrEngine) → MethodChannel('ocr/system')
///                          → SancaskOcrEnginePlugin (THIS FILE — thin)
///                              → SanCaskOcrCore (core — VisionKit)
/// ```
public class SancaskOcrEnginePlugin: NSObject, FlutterPlugin {

    private let core = SanCaskOcrCore()

    public static func register(with registrar: FlutterPluginRegistrar) {
        let channel = FlutterMethodChannel(
            name: "ocr/system",
            binaryMessenger: registrar.messenger()
        )
        let instance = SancaskOcrEnginePlugin()
        registrar.addMethodCallDelegate(instance, channel: channel)
    }

    public func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        switch call.method {
        case "isAvailable":
            // VisionKit is available on iOS 13+; we always have it.
            result(true)

        case "recognize":
            guard let args = call.arguments as? [String: Any],
                  let imagePath = args["path"] as? String else {
                result(FlutterError(
                    code: "invalid_argument",
                    message: "Expected a 'path' argument",
                    details: nil
                ))
                return
            }
            core.recognize(imagePath: imagePath) { ocrResult in
                switch ocrResult {
                case .success(let blocks):
                    result(blocks)
                case .failure(let error):
                    result(FlutterError(
                        code: "ocr_failed",
                        message: error.localizedDescription,
                        details: nil
                    ))
                }
            }

        default:
            result(FlutterMethodNotImplemented)
        }
    }
}
