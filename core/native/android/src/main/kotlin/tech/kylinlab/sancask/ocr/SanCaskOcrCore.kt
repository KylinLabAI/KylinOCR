package tech.kylinlab.sancask.ocr

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.util.Log
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.Text
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import com.huawei.hms.mlsdk.MLAnalyzerFactory
import com.huawei.hms.mlsdk.common.MLFrame
import com.huawei.hms.mlsdk.text.MLText
import java.io.File

/**
 * SanCaskOcrCore — platform-native OCR implementation for Android.
 *
 * This is the **core** OCR module. It has NO Flutter dependency — it only
 * uses Android system APIs and on-device ML SDKs. The Dart wrapper's Flutter
 * plugin calls this class via a thin binding layer.
 *
 * ## Multi-engine fallback (single universal APK)
 *
 * Old HarmonyOS (1~4, which is Android-compatible), Xiaomi, OPPO, vivo, Pixel
 * and all other Android brands are served by ONE APK. At runtime the engine is
 * selected automatically based on what the device offers:
 *
 *   1. HMS ML Kit OCR    — Huawei old HarmonyOS / EMUI devices (NPU-accelerated)
 *   2. Google ML Kit OCR — Pixel and GMS devices (offline Chinese model)
 *   3. PaddleOCR (local) — Xiaomi / OPPO / vivo and all devices without HMS or GMS
 *
 * All three SDKs coexist in the same APK; only the matching code path executes.
 * The fallback chain also handles per-engine runtime failures (e.g. HMS present
 * but model not downloaded → falls through to Google ML Kit → PaddleOCR).
 *
 * ## Rotation detection strategy (optimized for ~90% upright images)
 *
 * Approximately 90% of incoming images carry zero rotational offset, so we
 * always try 0° first and only invoke rotation detection when validation fails.
 * The detection strategy depends on which engine is running:
 *
 * **System engines (HMS / Google ML Kit)** — multi-pass text scanning.
 * System OCR is fast (system-level optimization) and uses low resources, so we
 * can afford to run it multiple times. The order is:
 *   0° → CCW90° (rotate −90°) → CW90° (rotate +90°) → 180°.
 * After each pass, `OcrResultValidator` checks whether the recognized text
 * has plausible reading order (header keywords at top, footer keywords at
 * bottom). The first orientation that passes validation is returned.
 * Text scanning incurs minimal cost; full recognition only runs once at the
 * correct orientation (validated orientation).
 *
 * **Local AI engine (PaddleOCR det + rec)** — PaddleOCR-cls model.
 * Local det + rec is expensive, so multi-pass would be costly. Instead:
 *   1. Run PaddleOCR at 0°.
 *   2. Validate the output text.
 *   3. If invalid, invoke the PaddleOCR cls model (lightweight, ~1.2 MB) to
 *      detect the actual deflection angle (0°/180°). cls is far cheaper than
 *      a second det + rec pass.
 *   4. Rotate the image by the detected angle and run PaddleOCR again.
 *
 * The validator is a port of the labeling tool's `scoreByReadingOrder`
 * algorithm (see `bingli_label/docs/ocr-algorithm.md`): it uses Chinese
 * medical-document header/footer keyword lists and position-based scoring to
 * detect whether the OCR output has a sensible reading order. This is a pure
 * text heuristic — no AI model — and consumes negligible resources.
 *
 * ## PaddleOCR pipeline (det + rec)
 *
 * The PaddleOCR fallback engine uses the full det + rec pipeline (not rec alone):
 *   1. det detects text regions → quadrilateral bounding boxes
 *   2. each box is cropped from the original image
 *   3. rec recognizes text on each crop
 *   4. results are combined: {box + text + confidence}
 *
 * rec alone cannot process multi-line images; det is an essential prerequisite.
 * The combined pipeline is exposed via the `sancask_ocr` C API (see
 * `core/local/OCR/PaddleOCR/`).
 *
 * HarmonyOS NEXT uses a separate HAP build with its own Core Vision core at
 * `core/native/ohos/`; this Android core does NOT run on HarmonyOS NEXT.
 *
 * @param context Android Context (application or activity).
 */
/** A single OCR engine invocation: run on bitmap, report via callbacks.
 *  Declared at top level because Kotlin does not support nested type aliases. */
private typealias Engine = (
    bitmap: Bitmap,
    onSuccess: (List<Map<String, Any>>) -> Unit,
    onError: (String) -> Unit
) -> Unit

class SanCaskOcrCore(private val context: Context) {

    companion object {
        private const val TAG = "SanCaskOcrCore"

        // Asset paths for PaddleOCR models (inside app's assets/ directory)
        // cls lives under RotationDetect/PaddleDetect; det + rec under OCR/PaddleOCR.
        private const val CLS_MODEL_ASSET = "models/cls/ch_ppocr_mobile_v2.0_cls.onnx"
        private const val DET_MODEL_ASSET = "models/det/ch_PP-OCRv4_det_infer.onnx"
        private const val REC_MODEL_ASSET = "models/rec/ch_PP-OCRv4_rec_infer.onnx"
        private const val REC_DICT_ASSET = "models/rec/ppocr_keys_v1.txt"

        // Maximum OCR results to return from the combined det+rec pipeline.
        private const val MAX_OCR_RESULTS = 64

        // Rotation angles to try (in order) for system engines' multi-pass scan.
        // 0° is tried first because ~90% of images are upright.
        // CCW90° (rotate -90) tests images rotated CW90°.
        // CW90°  (rotate +90) tests images rotated CCW90°.
        // 180°   tests upside-down images.
        private val ROTATION_ANGLES = listOf(0, -90, 90, 180)

        init {
            try {
                System.loadLibrary("sancask_ocr_jni")
            } catch (e: UnsatisfiedLinkError) {
                Log.w(TAG, "JNI library 'sancask_ocr_jni' not loaded: ${e.message}")
            }
        }

        /**
         * OcrResultValidator — text-based orientation validator.
         *
         * Port of the labeling tool's `scoreByReadingOrder` algorithm
         * (see `bingli_label/docs/ocr-algorithm.md` and `pre_label.swift`).
         *
         * At the correct orientation, medical documents have predictable
         * structure: header keywords (医院, 病历, …) appear at the TOP, and
         * footer keywords (签名, 医师, …) appear at the BOTTOM. We sort OCR
         * blocks in reading order (top-to-bottom, left-to-right) and score by
         * checking if keywords appear in their expected positions.
         *
         * This is a pure text heuristic — no AI model — and consumes negligible
         * resources. It is cheaper than PaddleOCR-cls and is used to validate
         * the 0° pass before invoking any rotation detection.
         */
        private object OcrResultValidator {

            // Keywords that almost always appear at the TOP of a medical document.
            private val headerKeywords = listOf(
                "医院", "病历", "报告单", "处方", "门诊",
                "住院", "体检", "医疗", "诊断", "发票",
                "收据", "费用", "证明", "申请单", "影像",
                "病理", "检验报告", "检查报告"
            )

            // Keywords that almost always appear at the BOTTOM of a medical document.
            private val footerKeywords = listOf(
                "签名", "流水号", "医师", "审核",
                "报告日期", "报告时间", "检验日期",
                "送检", "就诊日期", "就诊时间",
                "操作者", "检验师", "打印",
                "收款人", "終款人", "交款人", "收款"
            )

            /** Page-number pattern: line contains both "第" and "页". */
            private fun isPageNumber(line: String): Boolean =
                line.contains("第") && line.contains("页")

            /**
             * Sort OCR blocks in reading order: top-to-bottom, left-to-right
             * within the same row (using ~50% of average block height as row
             * tolerance, matching the labeling tool's 1% image-height heuristic).
             */
            private fun sortByReadingOrder(blocks: List<Map<String, Any>>): List<Map<String, Any>> {
                if (blocks.size <= 1) return blocks

                // Compute average block height for row-grouping tolerance.
                val heights = blocks.mapNotNull { block ->
                    val bbox = block["bbox"] as? List<*> ?: return@mapNotNull null
                    val top = (bbox.getOrNull(1) as? Int) ?: return@mapNotNull null
                    val bottom = (bbox.getOrNull(3) as? Int) ?: return@mapNotNull null
                    if (bottom > top) bottom - top else null
                }
                val avgHeight = if (heights.isNotEmpty()) heights.average() else 20.0
                val rowTolerance = (avgHeight * 0.5).toInt().coerceAtLeast(1)

                return blocks.sortedWith(compareBy(
                    {
                        // Row index: blocks on the same horizontal row share a quotient.
                        val bbox = it["bbox"] as? List<*>
                        val top = (bbox?.getOrNull(1) as? Int) ?: 0
                        top / rowTolerance
                    },
                    {
                        // Left position within the row.
                        val bbox = it["bbox"] as? List<*>
                        (bbox?.getOrNull(0) as? Int) ?: 0
                    }
                ))
            }

            /**
             * Score OCR results by reading order.
             *
             * Higher score = more likely correct orientation. Header keywords
             * in the header zone (first 3 lines / top third) add points; footer
             * keywords there subtract points (and vice versa for the footer zone).
             * Page numbers at the bottom add points; at the top, they subtract.
             *
             * Weights: header/footer zones (first/last 3 lines) = 3x; top/bottom
             * thirds = 1x.
             */
            fun score(blocks: List<Map<String, Any>>): Double {
                if (blocks.size < 2) return 0.0

                val sorted = sortByReadingOrder(blocks)
                val lines = sorted.map { (it["text"] as? String) ?: "" }

                var score: Double = 0.0

                // --- Header zone: first 3 lines (3x weight) ---
                val headerZone = lines.take(minOf(3, lines.size))
                for (line in headerZone) {
                    for (kw in headerKeywords) if (line.contains(kw)) score += 3.0
                    for (kw in footerKeywords) if (line.contains(kw)) score -= 3.0
                    if (isPageNumber(line)) score -= 3.0
                }

                // --- Footer zone: last 3 lines (3x weight) ---
                val footerZone = lines.takeLast(minOf(3, lines.size))
                for (line in footerZone) {
                    for (kw in footerKeywords) if (line.contains(kw)) score += 3.0
                    for (kw in headerKeywords) if (line.contains(kw)) score -= 3.0
                    if (isPageNumber(line)) score += 3.0
                }

                // --- Top third (1x weight, supporting signal) ---
                val third = maxOf(1, lines.size / 3)
                val topLines = lines.take(third)
                for (line in topLines) {
                    for (kw in headerKeywords) if (line.contains(kw)) score += 1.0
                    for (kw in footerKeywords) if (line.contains(kw)) score -= 1.0
                    if (isPageNumber(line)) score -= 1.0
                }

                // --- Bottom third (1x weight, supporting signal) ---
                val bottomLines = lines.takeLast(third)
                for (line in bottomLines) {
                    for (kw in footerKeywords) if (line.contains(kw)) score += 1.0
                    for (kw in headerKeywords) if (line.contains(kw)) score -= 1.0
                    if (isPageNumber(line)) score += 1.0
                }

                return score
            }

            /**
             * Check whether OCR results indicate a correct orientation.
             *
             * - Empty results → invalid (likely wrong rotation or blank image).
             * - Score > 0 → valid (header/footer keywords in expected positions).
             * - Score < 0 → invalid (keywords in wrong positions → rotated).
             * - Score == 0 → ambiguous; fall back to text quality: if we got
             *   enough recognizable Chinese characters, assume correct.
             */
            fun isValid(blocks: List<Map<String, Any>>): Boolean {
                if (blocks.isEmpty()) return false
                val s = score(blocks)
                if (s > 0) return true
                if (s < 0) return false
                // Score == 0: no keywords found — check text quality.
                val totalText = blocks.joinToString("") { (it["text"] as? String) ?: "" }
                val chineseCount = totalText.count { it in '\u4e00'..'\u9fff' }
                return chineseCount >= 5
            }
        }
    }

    // -------------------------------------------------------------------
    //  JNI declarations (implemented in sancask_jni.cpp)
    // -------------------------------------------------------------------

    // cls (direction classification) — RotationDetect/PaddleDetect
    private external fun nativeClsCreate(modelPath: String): Long
    private external fun nativeClsClassify(handle: Long, bitmap: Bitmap): Int
    private external fun nativeClsDestroy(handle: Long)

    // ocr (combined det + rec pipeline) — OCR/PaddleOCR
    // Returns the actual result count (≥0) or -1 on error.
    // Fills outBoxesAndConfs with [n*9] floats (4-point box + confidence per result),
    // and outTexts with [n] strings.
    private external fun nativeOcrCreate(
        detModelPath: String, recModelPath: String, dictPath: String
    ): Long
    private external fun nativeOcrRecognize(
        handle: Long, bitmap: Bitmap,
        outBoxesAndConfs: FloatArray, outTexts: Array<String?>, maxResults: Int
    ): Int
    private external fun nativeOcrDestroy(handle: Long)

    // Lazy-initialized engine handles (0 = not loaded)
    @Volatile private var clsHandle: Long = 0L
    @Volatile private var ocrHandle: Long = 0L

    // -------------------------------------------------------------------
    //  Public API
    // -------------------------------------------------------------------

    /**
     * Recognize text in an image file.
     *
     * Each engine handles rotation detection internally — there is no
     * pre-rotation step. See the class KDoc for the rotation strategy.
     *
     * @param imagePath Absolute filesystem path to the image.
     * @param onSuccess Called with a list of result maps. Each map has:
     *                  - "text":       String
     *                  - "bbox":       List<Int> = [left, top, right, bottom]
     *                                  (axis-aligned bounding box derived from
     *                                   the 4-point det box)
     *                  - "box":        List<Float> = [x0,y0, x1,y1, x2,y2, x3,y3]
     *                                  (4-point polygon from det, clockwise from
     *                                   top-left; only present for PaddleOCR)
     *                  - "confidence": Double
     * @param onError Called with an error message if all engines fail.
     */
    fun recognize(
        imagePath: String,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        val bitmap = try {
            BitmapFactory.decodeFile(imagePath)
        } catch (e: Exception) {
            onError("Cannot decode image: $imagePath (${e.message})")
            return
        }
        if (bitmap == null) {
            onError("Cannot decode image: $imagePath")
            return
        }

        // Build the fallback chain based on device capabilities.
        // Order: HMS ML Kit → Google ML Kit → PaddleOCR (always last resort).
        // Each engine handles its own rotation detection (no pre-rotation).
        val engines = mutableListOf<Engine>()
        if (isHmsAvailable()) engines.add(::recognizeWithHms)
        if (isGmsAvailable()) engines.add(::recognizeWithGoogleMlKit)
        engines.add(::recognizeWithPaddleOcr)

        tryEngineChain(bitmap, engines, 0, onSuccess, onError)
    }

    // -------------------------------------------------------------------
    //  Engine availability detection (reflection — no extra base deps)
    // -------------------------------------------------------------------

    /**
     * Check whether HMS Core is installed and usable on this device.
     * Uses reflection so the HMS base SDK need not be a separate dependency.
     */
    private fun isHmsAvailable(): Boolean {
        return try {
            val cls = Class.forName("com.huawei.hms.api.HuaweiApiAvailability")
            val instance = cls.getMethod("getInstance").invoke(null)
            val result = cls.getMethod("isHuaweiMobileServicesAvailable", Context::class.java)
                .invoke(instance, context) as Int
            result == 0  // ConnectionResult.SUCCESS
        } catch (e: Throwable) {
            false
        }
    }

    /**
     * Check whether Google Play Services is installed and usable on this device.
     * Uses reflection so the GMS base SDK need not be a separate dependency.
     */
    private fun isGmsAvailable(): Boolean {
        return try {
            val cls = Class.forName("com.google.android.gms.common.GoogleApiAvailability")
            val instance = cls.getMethod("getInstance").invoke(null)
            val result = cls.getMethod("isGooglePlayServicesAvailable", Context::class.java)
                .invoke(instance, context) as Int
            result == 0  // ConnectionResult.SUCCESS
        } catch (e: Throwable) {
            false
        }
    }

    // -------------------------------------------------------------------
    //  Multi-pass rotation scan (for system OCR engines)
    // -------------------------------------------------------------------

    /**
     * Try OCR at multiple rotation angles, returning the first orientation
     * that passes `OcrResultValidator.isValid`.
     *
     * System engines (HMS / Google ML Kit) are fast and use low resources, so
     * we can afford to run them multiple times. Text scanning incurs minimal
     * cost; only the validated orientation's full results are returned.
     *
     * Order: 0° → CCW90° → CW90° → 180° (0° first because ~90% of images
     * are upright). If none pass validation, returns the best-scoring result
     * as a best-effort fallback.
     *
     * @param bitmap Original (unmodified) source bitmap.
     * @param engineName Human-readable engine name for logging.
     * @param singlePass Function that runs one OCR pass on a (possibly rotated)
     *                   bitmap and reports results via callbacks.
     */
    private fun recognizeWithMultiPass(
        bitmap: Bitmap,
        engineName: String,
        singlePass: (Bitmap, (List<Map<String, Any>>) -> Unit, (String) -> Unit) -> Unit,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        var bestBlocks: List<Map<String, Any>>? = null
        var bestScore = Double.NEGATIVE_INFINITY

        fun tryRotation(index: Int) {
            if (index >= ROTATION_ANGLES.size) {
                // All rotations tried, none clearly valid.
                // Return best-effort results if we got any text at all.
                val best = bestBlocks
                if (best != null && best.isNotEmpty()) {
                    Log.w(TAG, "$engineName: no rotation passed validation; " +
                        "returning best score ($bestScore) as best-effort")
                    onSuccess(best)
                } else {
                    onError("$engineName: all rotations produced no valid results")
                }
                return
            }

            val angle = ROTATION_ANGLES[index]
            val rotated = if (angle == 0) bitmap else rotateBitmap(bitmap, angle)
            singlePass(rotated, { blocks ->
                val s = OcrResultValidator.score(blocks)
                if (s > bestScore) {
                    bestScore = s
                    bestBlocks = blocks
                }
                if (OcrResultValidator.isValid(blocks)) {
                    Log.d(TAG, "$engineName: rotation $angle° passed validation (score=$s)")
                    onSuccess(blocks)
                } else {
                    Log.d(TAG, "$engineName: rotation $angle° failed validation (score=$s), trying next")
                    tryRotation(index + 1)
                }
            }, { error ->
                Log.w(TAG, "$engineName: rotation $angle° error: $error")
                tryRotation(index + 1)
            })
        }

        tryRotation(0)
    }

    // -------------------------------------------------------------------
    //  Engine 1: HMS ML Kit OCR (multi-pass with validation)
    // -------------------------------------------------------------------

    private fun recognizeWithHms(
        bitmap: Bitmap,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        recognizeWithMultiPass(bitmap, "HMS ML Kit", ::runHmsSinglePass, onSuccess, onError)
    }

    /** Single OCR pass with HMS ML Kit on a (possibly rotated) bitmap. */
    private fun runHmsSinglePass(
        bitmap: Bitmap,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        try {
            val analyzer = MLAnalyzerFactory.getInstance().localTextAnalyzer
            val frame = MLFrame.fromBitmap(bitmap)
            analyzer.asyncAnalyseFrame(frame)
                .addOnSuccessListener { mlText: MLText ->
                    val blocks = mutableListOf<Map<String, Any>>()
                    for (block in mlText.blocks) {
                        for (line in block.contents) {
                            val border = line.border
                            blocks.add(mapOf(
                                "text" to (line.stringValue ?: ""),
                                "bbox" to listOf(
                                    border.left, border.top,
                                    border.right, border.bottom
                                ),
                                // HMS ML Kit doesn't expose per-line confidence.
                                "confidence" to 1.0
                            ))
                        }
                    }
                    analyzer.stop()
                    onSuccess(blocks)
                }
                .addOnFailureListener { e ->
                    analyzer.stop()
                    onError("HMS ML Kit OCR failed: ${e.message}")
                }
        } catch (e: Throwable) {
            onError("HMS ML Kit OCR error: ${e.message}")
        }
    }

    // -------------------------------------------------------------------
    //  Engine 2: Google ML Kit OCR (multi-pass with validation)
    // -------------------------------------------------------------------

    private fun recognizeWithGoogleMlKit(
        bitmap: Bitmap,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        recognizeWithMultiPass(bitmap, "Google ML Kit", ::runGoogleSinglePass, onSuccess, onError)
    }

    /** Single OCR pass with Google ML Kit on a (possibly rotated) bitmap. */
    private fun runGoogleSinglePass(
        bitmap: Bitmap,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        try {
            val recognizer = TextRecognition.getClient(
                ChineseTextRecognizerOptions.Builder().build()
            )
            val image = InputImage.fromBitmap(bitmap, 0)
            recognizer.process(image)
                .addOnSuccessListener { visionText: Text ->
                    val blocks = mutableListOf<Map<String, Any>>()
                    for (block in visionText.textBlocks) {
                        for (line in block.lines) {
                            val rect = line.boundingBox
                            blocks.add(mapOf(
                                "text" to line.text,
                                "bbox" to listOf(
                                    rect?.left ?: 0,
                                    rect?.top ?: 0,
                                    rect?.right ?: 0,
                                    rect?.bottom ?: 0
                                ),
                                // Google ML Kit v2 on-device doesn't expose
                                // per-line confidence; report 1.0 (same as ohos).
                                "confidence" to 1.0
                            ))
                        }
                    }
                    recognizer.close()
                    onSuccess(blocks)
                }
                .addOnFailureListener { e ->
                    recognizer.close()
                    onError("Google ML Kit OCR failed: ${e.message}")
                }
        } catch (e: Throwable) {
            onError("Google ML Kit OCR error: ${e.message}")
        }
    }

    // -------------------------------------------------------------------
    //  Engine 3: PaddleOCR (local fallback — 0° → validate → cls → rotate)
    // -------------------------------------------------------------------

    /**
     * PaddleOCR text recognition — the terminal fallback for devices without
     * HMS Core or GMS (Xiaomi, OPPO, vivo, …).
     *
     * Uses the FULL PaddleOCR pipeline: det (text detection) → crop text
     * regions → rec (text recognition). This is necessary because rec alone
     * cannot process multi-line images — it only works on single-line text
     * crops produced by det.
     *
     * Rotation detection (optimized for ~90% upright images):
     *   1. Run PaddleOCR at 0°.
     *   2. Validate the output text with `OcrResultValidator`.
     *   3. If valid, return results immediately (no cls cost — covers ~90%).
     *   4. If invalid, invoke PaddleOCR cls (lightweight, ~1.2 MB) to detect
     *      0°/180° deflection.
     *   5. If cls detects 180°, rotate the image and run PaddleOCR again.
     *
     * The cls model is far cheaper than a second det + rec pass, so we use it
     * instead of multi-pass OCR for the local engine. The current cls model
     * only detects 0°/180°; if validation fails at 0° but cls reports 0°, the
     * image may be rotated 90°/270° (not detectable by cls). In that case we
     * return the 0° results as a best-effort fallback.
     */
    private fun recognizeWithPaddleOcr(
        bitmap: Bitmap,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        val handle = getOcrHandle()
        if (handle == 0L) {
            onError("PaddleOCR engine not available (model files missing)")
            return
        }

        // --- Step 1: Run PaddleOCR at 0° ---
        val blocks0 = runPaddleOcrSync(bitmap, handle)
        if (blocks0 == null) {
            onError("PaddleOCR returned error at 0°")
            return
        }

        // --- Step 2: Validate the 0° output ---
        if (OcrResultValidator.isValid(blocks0)) {
            Log.d(TAG, "PaddleOCR: 0° passed validation — returning immediately")
            onSuccess(blocks0)
            return
        }

        // --- Step 3: Validation failed — invoke cls to detect 0°/180° ---
        Log.d(TAG, "PaddleOCR: 0° failed validation — invoking cls for angle detection")
        val clsResult = runClsClassify(bitmap)

        when (clsResult) {
            1 -> {
                // --- Step 4: 180° detected — rotate and rerun ---
                Log.d(TAG, "PaddleOCR: cls detected 180° rotation — rerunning on rotated image")
                val rotated = rotateBitmap(bitmap, 180)
                val blocks180 = runPaddleOcrSync(rotated, handle)
                if (blocks180 != null) {
                    onSuccess(blocks180)
                } else {
                    // Rotation didn't help (engine error) — return 0° best-effort.
                    Log.w(TAG, "PaddleOCR: 180° rerun failed — returning 0° best-effort")
                    onSuccess(blocks0)
                }
            }
            0 -> {
                // cls says 0°, but validation failed. The image may be rotated
                // 90°/270° (not detectable by the current cls model). Return
                // 0° results as best-effort — extending cls to 4-angle detection
                // would handle this in the future.
                Log.w(TAG, "PaddleOCR: cls=0° but validation failed — possibly 90°/270° " +
                    "(cls only detects 0°/180°); returning 0° best-effort")
                onSuccess(blocks0)
            }
            else -> {
                // cls unavailable or errored — return 0° best-effort.
                Log.w(TAG, "PaddleOCR: cls unavailable ($clsResult) — returning 0° best-effort")
                onSuccess(blocks0)
            }
        }
    }

    /**
     * Run one synchronous PaddleOCR pass and convert JNI output to result maps.
     * Returns null on engine error, or a (possibly empty) list of result maps.
     */
    private fun runPaddleOcrSync(bitmap: Bitmap, handle: Long): List<Map<String, Any>>? {
        return try {
            // Pre-allocate output buffers.
            // Format: 9 floats per result (8 coords + confidence), n results.
            val boxesAndConfs = FloatArray(MAX_OCR_RESULTS * 9)
            val texts = arrayOfNulls<String>(MAX_OCR_RESULTS)

            val count = nativeOcrRecognize(
                handle, bitmap, boxesAndConfs, texts, MAX_OCR_RESULTS
            )

            if (count < 0) return null
            if (count == 0) return emptyList()

            val blocks = mutableListOf<Map<String, Any>>()
            for (i in 0 until count) {
                val base = i * 9
                val x0 = boxesAndConfs[base + 0]; val y0 = boxesAndConfs[base + 1]
                val x1 = boxesAndConfs[base + 2]; val y1 = boxesAndConfs[base + 3]
                val x2 = boxesAndConfs[base + 4]; val y2 = boxesAndConfs[base + 5]
                val x3 = boxesAndConfs[base + 6]; val y3 = boxesAndConfs[base + 7]
                val confidence = boxesAndConfs[base + 8].toDouble()
                val text = texts[i] ?: ""

                // Derive axis-aligned bbox from the 4-point polygon.
                val left = minOf(x0, x1, x2, x3).toInt()
                val top = minOf(y0, y1, y2, y3).toInt()
                val right = maxOf(x0, x1, x2, x3).toInt()
                val bottom = maxOf(y0, y1, y2, y3).toInt()

                blocks.add(mapOf(
                    "text" to text,
                    "bbox" to listOf(left, top, right, bottom),
                    // Preserve the 4-point polygon for callers that need it
                    // (e.g. perspective correction, document layout analysis).
                    "box" to listOf(x0, y0, x1, y1, x2, y2, x3, y3),
                    "confidence" to confidence
                ))
            }
            blocks
        } catch (e: Throwable) {
            Log.w(TAG, "PaddleOCR sync error: ${e.message}")
            null
        }
    }

    /**
     * Run cls (direction classification) on a bitmap.
     * Returns: 0 = 0° (upright), 1 = 180° (upside-down), -1 = unavailable/error.
     */
    private fun runClsClassify(bitmap: Bitmap): Int {
        val handle = getClsHandle() ?: return -1
        return try {
            nativeClsClassify(handle, bitmap)
        } catch (e: Throwable) {
            Log.w(TAG, "cls classify failed: ${e.message}")
            -1
        }
    }

    // -------------------------------------------------------------------
    //  cls handle management
    // -------------------------------------------------------------------

    private fun getClsHandle(): Long? {
        if (clsHandle != 0L) return clsHandle
        return try {
            val modelPath = ensureAssetFile(CLS_MODEL_ASSET)
            val handle = nativeClsCreate(modelPath)
            if (handle != 0L) {
                clsHandle = handle
                handle
            } else {
                Log.w(TAG, "cls model failed to load from $modelPath")
                null
            }
        } catch (e: Throwable) {
            Log.w(TAG, "cls init failed: ${e.message}")
            null
        }
    }

    /**
     * Get (or lazily create) the combined det+rec OCR engine handle.
     * Falls back to 0 if any model file is missing or creation fails.
     */
    private fun getOcrHandle(): Long {
        if (ocrHandle != 0L) return ocrHandle
        return try {
            val detModelPath = ensureAssetFile(DET_MODEL_ASSET)
            val recModelPath = ensureAssetFile(REC_MODEL_ASSET)
            val dictPath = ensureAssetFile(REC_DICT_ASSET)
            val handle = nativeOcrCreate(detModelPath, recModelPath, dictPath)
            if (handle != 0L) {
                ocrHandle = handle
            }
            handle
        } catch (e: Throwable) {
            Log.w(TAG, "ocr (det+rec) init failed: ${e.message}")
            0L
        }
    }

    // -------------------------------------------------------------------
    //  Fallback chain driver
    // -------------------------------------------------------------------

    /**
     * Try engines in order. On success, deliver results. On failure, advance
     * to the next engine. If all engines fail, report the terminal error.
     */
    private fun tryEngineChain(
        bitmap: Bitmap,
        engines: List<Engine>,
        index: Int,
        onSuccess: (List<Map<String, Any>>) -> Unit,
        onError: (String) -> Unit
    ) {
        if (index >= engines.size) {
            onError("All OCR engines failed on this device")
            return
        }
        engines[index](bitmap, onSuccess) { error ->
            Log.w(TAG, "Engine ${index + 1}/${engines.size} failed: $error")
            tryEngineChain(bitmap, engines, index + 1, onSuccess, onError)
        }
    }

    // -------------------------------------------------------------------
    //  Utilities
    // -------------------------------------------------------------------

    /**
     * Copy an asset file to the cache directory (if not already cached) and
     * return its filesystem path. The C API needs real file paths; Android
     * assets are only accessible via AssetManager.
     */
    private fun ensureAssetFile(assetPath: String): String {
        val cacheFile = File(context.cacheDir, assetPath)
        if (!cacheFile.exists()) {
            cacheFile.parentFile?.mkdirs()
            context.assets.open(assetPath).use { input ->
                cacheFile.outputStream().use { output -> input.copyTo(output) }
            }
        }
        return cacheFile.absolutePath
    }

    /**
     * Rotate a bitmap by the given degrees (positive = clockwise).
     * Used for multi-pass rotation scanning and cls-driven correction.
     */
    private fun rotateBitmap(bitmap: Bitmap, degrees: Int): Bitmap {
        val matrix = Matrix()
        matrix.postRotate(degrees.toFloat())
        return Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, matrix, true)
    }

    /**
     * Release native resources. Call when the engine is no longer needed
     * (e.g. app shutdown) to free ONNX Runtime sessions.
     */
    fun release() {
        if (clsHandle != 0L) {
            try { nativeClsDestroy(clsHandle) } catch (e: Throwable) { }
            clsHandle = 0L
        }
        if (ocrHandle != 0L) {
            try { nativeOcrDestroy(ocrHandle) } catch (e: Throwable) { }
            ocrHandle = 0L
        }
    }
}
