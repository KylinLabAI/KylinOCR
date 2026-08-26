// test_runner.kt — unified test runner for Android.
//
// Calls SanCaskOcrCore (our engine), NOT ML Kit directly.
// This verifies that OUR Android engine code works correctly.
//
// IMPORTANT: Android cannot run standalone command-line executables.
// This file is compiled into an Android instrumented test (androidTest)
// that runs on a device or emulator:
//   1. Add core/native/android/src/main/kotlin/.../SanCaskOcrCore.kt
//      to the androidTest source set (or reference via build.gradle)
//   2. Add this file to the androidTest source set
//   3. Add test images to androidTest/assets/ (copy from test/testfiles/)
//   4. Run: ./gradlew connectedAndroidTest
//
// The JSON output schema is identical to other platforms
// (platform/engine/latency_ms/blocks/text/etc.).

package tech.kylinlab.sancask.ocr.test

import android.content.Context
import android.graphics.BitmapFactory
import org.json.JSONArray
import org.json.JSONObject
import tech.kylinlab.sancask.ocr.SanCaskOcrCore
import java.io.File

/// Android test runner — runs on-device via instrumented tests.
///
/// Usage from an instrumented test:
///   val runner = AndroidTestRunner(context)
///   val results = runner.runAllTests(testfilesDir)
///   // results: List<JSONObject> — one per test image
class AndroidTestRunner(private val context: Context) {

    /// Run OCR on a single image and return a JSON-compatible result.
    ///
    /// Blocks the calling thread until OCR completes. Call from a
    /// background thread or use runBlocking.
    fun runTest(imagePath: String): JSONObject {
        // Load image dimensions
        val options = BitmapFactory.Options()
        options.inJustDecodeBounds = true
        BitmapFactory.decodeFile(imagePath, options)
        val imageWidth = options.outWidth
        val imageHeight = options.outHeight

        // --- Call OUR engine, not ML Kit directly ---
        val core = SanCaskOcrCore(context)
        val startTime = System.nanoTime()

        // SanCaskOcrCore uses callbacks — use a latch to block
        val latch = java.util.concurrent.CountDownLatch(1)
        var resultBlocks: List<Map<String, Any>> = emptyList()
        var resultError: String? = null

        core.recognize(
            imagePath = imagePath,
            onSuccess = { blocks ->
                resultBlocks = blocks
                latch.countDown()
            },
            onError = { error ->
                resultError = error
                latch.countDown()
            }
        )
        latch.await()

        val latencyMs = (System.nanoTime() - startTime) / 1_000_000

        if (resultError != null) {
            return JSONObject().put("error", "SanCaskOcrCore failed: $resultError")
        }

        // Sort blocks by bbox y1 (top), then x1 (left)
        val sorted = resultBlocks.sortedWith(compareBy(
            { (it["bbox"] as? List<Int>)?.get(1) ?: 0 },
            { (it["bbox"] as? List<Int>)?.get(0) ?: 0 }
        ))

        val confidences = sorted.mapNotNull { it["confidence"] as? Double }
        val textLines = sorted.mapNotNull { it["text"] as? String }
        val blockCount = confidences.size
        val minConf = confidences.minOrNull() ?: 0.0
        val maxConf = confidences.maxOrNull() ?: 0.0
        val avgConf = if (blockCount > 0) confidences.sum() / blockCount else 0.0

        return JSONObject().apply {
            put("platform", "Android")
            put("engine", "SanCaskOcrCore")
            put("image_path", imagePath)
            put("image_width", imageWidth)
            put("image_height", imageHeight)
            put("latency_ms", latencyMs)
            put("blocks", blockCount)
            put("min_conf", minConf)
            put("max_conf", maxConf)
            put("avg_conf", avgConf)
            put("text", textLines.joinToString("\n"))
        }
    }

    /// Run OCR on all test images in the given directory.
    fun runAllTests(testfilesDir: String): List<JSONObject> {
        val dir = File(testfilesDir)
        if (!dir.isDirectory) return emptyList()

        val imageFiles = dir.listFiles { file ->
            file.extension.lowercase() in setOf("jpg", "jpeg", "png")
        }?.sortedBy { it.name } ?: emptyList()

        return imageFiles.map { file ->
            runTest(file.absolutePath)
        }
    }

    /// Save results as JSON to the app's files directory.
    fun saveResults(results: List<JSONObject>, filename: String = "test_results.json") {
        val jsonArray = JSONArray()
        results.forEach { jsonArray.put(it) }

        val outFile = File(context.filesDir, filename)
        outFile.writeText(jsonArray.toString(2))
        println("Results saved to: ${outFile.absolutePath}")
    }
}
