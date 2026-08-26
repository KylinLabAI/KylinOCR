package tech.kylinlab.sancask.ocr

import android.content.Context
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.MethodChannel.MethodCallHandler
import io.flutter.plugin.common.MethodChannel.Result

/**
 * SancaskOcrEnginePlugin — THIN Flutter binding for Android.
 *
 * This plugin is the only piece that knows about Flutter. It registers
 * the `ocr/system` MethodChannel and delegates all OCR work to
 * [SanCaskOcrCore] (in core/native/android/), which has no Flutter
 * dependency.
 *
 * Architecture:
 * ```
 *   Dart (OcrEngine) → MethodChannel('ocr/system')
 *                          → SancaskOcrEnginePlugin (THIS FILE — thin)
 *                              → SanCaskOcrCore (core — ML Kit)
 * ```
 */
class SancaskOcrEnginePlugin : FlutterPlugin, MethodCallHandler {

    private lateinit var channel: MethodChannel
    private var context: Context? = null
    private var core: SanCaskOcrCore? = null

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        context = binding.applicationContext
        core = SanCaskOcrCore(binding.applicationContext)
        channel = MethodChannel(binding.binaryMessenger, "ocr/system")
        channel.setMethodCallHandler(this)
    }

    override fun onMethodCall(call: MethodCall, result: Result) {
        when (call.method) {
            "isAvailable" -> {
                // ML Kit is bundled; always available.
                result.success(true)
            }

            "recognize" -> {
                val imagePath = call.argument<String>("path")
                if (imagePath == null) {
                    result.error("invalid_argument", "Expected a 'path' argument", null)
                    return
                }
                core?.recognize(
                    imagePath = imagePath,
                    onSuccess = { blocks -> result.success(blocks) },
                    onError = { msg -> result.error("ocr_failed", msg, null) }
                ) ?: result.error("no_context", "Plugin not attached", null)
            }

            else -> result.notImplemented()
        }
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        channel.setMethodCallHandler(null)
        context = null
        core = null
    }
}
