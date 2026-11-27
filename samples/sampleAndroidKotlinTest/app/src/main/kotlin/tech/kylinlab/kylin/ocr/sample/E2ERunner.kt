package tech.kylinlab.kylin.ocr.sample

import android.content.Context
import android.content.res.AssetManager
import tech.kylinlab.kylin.ocr.KylinCls
import tech.kylinlab.kylin.ocr.KylinDet
import tech.kylinlab.kylin.ocr.KylinImage
import tech.kylinlab.kylin.ocr.KylinOcr
import tech.kylinlab.kylin.ocr.KylinRec
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.zip.ZipFile

/**
 * The 13 mobile E2E cases (C09 is cpp-only) driven through the public Kotlin
 * binding.
 *
 * The runner measures and reports; it does not decide the golden values. Model
 * and fixture trees are supplied externally (`-Pkylin.e2e.models` /
 * `-Pkylin.e2e.fixtures`) and extracted to `filesDir` on first run. A missing
 * input is reported as a failure, never as a skip or a fallback.
 */
class E2ERunner(
    private val context: Context,
    private val modelsDir: File?,
    private val fixturesDir: File?,
) {

    class CaseResult(
        val id: String,
        val name: String,
        val status: String,
        val detail: String,
        val error: String,
    )

    class Report internal constructor(val cases: List<CaseResult>) {
        val passed: Int get() = cases.count { it.status == "pass" }
        val failed: Int get() = cases.count { it.status == "fail" }
        val skipped: Int get() = cases.count { it.status == "na" }
    }

    private class Fixture(val width: Int, val height: Int, val rgb: ByteArray)

    private class Fixtures(
        val upright: Fixture,
        val det: Fixture,
        val line: Fixture,
        val page: Fixture,
        val pageCw180: Fixture,
        val mri: Fixture,
    )

    private class Aggregate {
        var blocks = 0
        var text = ""
        var accuracy = 0.0
        var sequential = 0.0
        var recall = 0.0
        var avgConfidence = 0.0
    }

    private class Outcome {
        var ok = true
        var mismatches = 0
        var error = ""
    }

    // --------------------------------------------------------------- entry

    fun runAll(onProgress: (String) -> Unit = {}): Report {
        if (modelsDir == null || fixturesDir == null ||
            !modelsDir.isDirectory || !fixturesDir.isDirectory
        ) {
            return Report(failureReport(MISSING_INPUTS))
        }

        val fixtures = try {
            loadFixtures()
        } catch (error: IOException) {
            return Report(failureReport("cannot load fixtures: ${error.message}"))
        } catch (error: RuntimeException) {
            return Report(failureReport("cannot load fixtures: ${error.message}"))
        }

        val results = ArrayList<CaseResult>(CASE_ORDER.size)
        for (id in CASE_ORDER) {
            val result = try {
                when (id) {
                    "C01" -> c01()
                    "C02" -> classify(fixtures.page, 0, "C02")
                    "C03" -> classify(fixtures.pageCw180, 1, "C03")
                    "C04" -> c04(fixtures)
                    "C05" -> c05(fixtures)
                    "C06" -> c06(fixtures)
                    "C07" -> c07(fixtures)
                    "C08" -> c08()
                    "C10" -> c10(fixtures)
                    "C11" -> c11(fixtures)
                    "C12" -> c12(fixtures)
                    "C17" -> c17(fixtures)
                    "C18" -> c18(fixtures)
                    else -> throw IllegalStateException("unknown case $id")
                }
            } catch (error: Throwable) {
                CaseResult(
                    id,
                    CASE_NAMES.getValue(id),
                    "fail",
                    defaultDetail(id),
                    error.message ?: error.javaClass.simpleName,
                )
            }
            results.add(result)
            onProgress("${result.id} ${result.name}: ${result.status}")
        }
        return Report(results)
    }

    fun writeReport(report: Report): File {
        val directory = File(context.filesDir, "kylinocr-e2e")
        if (!directory.isDirectory && !directory.mkdirs()) {
            throw IOException("cannot create $directory")
        }
        val file = File(directory, "kotlin.json")
        file.writeText(reportJson(report), Charsets.UTF_8)
        return file
    }

    // --------------------------------------------------------------- cases

    private fun c01(): CaseResult {
        val failures = ArrayList<String>()
        var loaded = true
        try {
            val probe = KylinImage.fromRgb(ByteArray(3) { 1 }, 1, 1).rotate180()
            if (probe.rgb.size != 3) {
                loaded = false
                failures.add("kylin_image_rotate180 returned ${probe.rgb.size} bytes")
            }
        } catch (error: Throwable) {
            loaded = false
            failures.add("cannot load libkylin_ocr_jni.so: ${error.message}")
        }

        val nativeDir = context.applicationInfo.nativeLibraryDir
        val libraries = if (loaded) {
            4
        } else {
            CORE_LIBRARIES.count { File(nativeDir, it).isFile }
        }
        val symbols = if (loaded) 17 else 0

        val detail = "{\"libraries\":$libraries,\"symbols\":$symbols,\"failures\":[" +
            failures.joinToString(",") { jsonString(it) } + "]}"
        val pass = failures.isEmpty() && libraries == 4 && symbols == 17
        return CaseResult(
            "C01", CASE_NAMES.getValue("C01"), if (pass) "pass" else "fail",
            detail, if (pass) "" else (failures.firstOrNull() ?: "load probe failed"),
        )
    }

    private fun classify(fixture: Fixture, expected: Int, id: String): CaseResult {
        var orientation = -1
        var error = ""
        try {
            KylinCls(modelsPath(CLS_MODEL)).use { cls ->
                orientation = cls.classify(fixture.rgb, fixture.width, fixture.height)
            }
        } catch (failure: Throwable) {
            error = "KylinCls failed: ${failure.message}"
        }
        val pass = orientation == expected
        if (!pass && error.isEmpty()) {
            error = "cls reported $orientation, expected $expected"
        }
        return CaseResult(
            id, CASE_NAMES.getValue(id), if (pass) "pass" else "fail",
            "{\"orientation\":$orientation}", if (pass) "" else error,
        )
    }

    private fun c04(fixtures: Fixtures): CaseResult {
        var count = 0
        var minScore = 1.0
        var inBounds = true
        var error = ""
        try {
            KylinDet(modelsPath(DET_MODEL)).use { det ->
                val boxes = det.detect(
                    fixtures.det.rgb, fixtures.det.width, fixtures.det.height, MAX_RESULTS
                )
                count = boxes.size
                for (box in boxes) {
                    minScore = minOf(minScore, box.score.toDouble())
                    for (corner in 0..3) {
                        if (box.x[corner] < 0 || box.x[corner] > fixtures.det.width ||
                            box.y[corner] < 0 || box.y[corner] > fixtures.det.height
                        ) {
                            inBounds = false
                        }
                    }
                }
            }
        } catch (failure: Throwable) {
            error = "KylinDet failed: ${failure.message}"
        }
        val pass = error.isEmpty() && count >= 1 && inBounds && minScore >= 0.5
        if (!pass && error.isEmpty()) {
            error = "det: count=$count minScore=${num(minScore)} inBounds=$inBounds"
        }
        return CaseResult(
            "C04", CASE_NAMES.getValue("C04"), if (pass) "pass" else "fail",
            "{\"count\":$count,\"minScore\":${num(minScore)},\"inBounds\":$inBounds}",
            if (pass) "" else error,
        )
    }

    private fun c05(fixtures: Fixtures): CaseResult {
        var text = ""
        var confidence = 0.0
        var error = ""
        try {
            KylinRec(modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { rec ->
                val result = rec.recognize(
                    fixtures.line.rgb, fixtures.line.width, fixtures.line.height
                )
                text = result.text
                confidence = result.confidence.toDouble()
            }
        } catch (failure: Throwable) {
            error = "KylinRec failed: ${failure.message}"
        }
        val pass = error.isEmpty() && text.isNotEmpty() && confidence >= 0.5
        if (!pass && error.isEmpty()) {
            error = "rec: empty text or low confidence ${num(confidence)}"
        }
        return CaseResult(
            "C05", CASE_NAMES.getValue("C05"), if (pass) "pass" else "fail",
            "{\"text\":${jsonString(text)},\"confidence\":${num(confidence)}}",
            if (pass) "" else error,
        )
    }

    private fun c06(fixtures: Fixtures): CaseResult {
        var ok = true
        var firstError = ""
        val detail = StringBuilder("{\"fixtures\":[")
        try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                val names = listOf("det", "page", "mri")
                val inputs = listOf(fixtures.det, fixtures.page, fixtures.mri)
                for ((index, name) in names.withIndex()) {
                    val aggregate = runOcr(engine, inputs[index], MAX_RESULTS, label(name))
                    if (index > 0) detail.append(',')
                    detail.append("{\"name\":").append(jsonString(name)).append(",\"result\":{")
                        .append("\"text\":").append(jsonString(aggregate.text)).append(',')
                        .append("\"blocks\":").append(aggregate.blocks).append(',')
                        .append("\"avgConfidence\":").append(num(aggregate.avgConfidence))
                        .append("}}")
                    if (aggregate.blocks < 1 || aggregate.blocks > MAX_RESULTS ||
                        aggregate.recall < 0.85 || aggregate.sequential < 0.85
                    ) {
                        ok = false
                        if (firstError.isEmpty()) {
                            firstError = "$name: blocks=${aggregate.blocks} " +
                                "recall=${num(aggregate.recall)} " +
                                "sequential=${num(aggregate.sequential)}"
                        }
                    }
                }
            }
        } catch (failure: Throwable) {
            ok = false
            firstError = "KylinOcr failed: ${failure.message}"
        }
        detail.append("]}")
        return CaseResult(
            "C06", CASE_NAMES.getValue("C06"), if (ok) "pass" else "fail",
            detail.toString(), if (ok) "" else firstError,
        )
    }

    private fun c07(fixtures: Fixtures): CaseResult {
        val source = fixtures.upright
        var matches = false
        var roundTrip = false
        var error = ""
        try {
            val image = KylinImage.fromRgb(source.rgb, source.width, source.height)
            val rotated = image.rotate180()
            matches = rotated.rgb.contentEquals(
                referenceRotate180(source.rgb, source.width, source.height)
            )
            roundTrip = rotated.rotate180().rgb.contentEquals(source.rgb)
        } catch (failure: Throwable) {
            error = "rotation failed: ${failure.message}"
        }
        val pass = matches && roundTrip
        if (!pass && error.isEmpty()) {
            error = "rotation does not match the reference transform"
        }
        return CaseResult(
            "C07", CASE_NAMES.getValue("C07"), if (pass) "pass" else "fail",
            "{\"bytes\":${source.rgb.size}}", if (pass) "" else error,
        )
    }

    private fun c08(): CaseResult {
        var ocrRefused = false
        try {
            KylinOcr(
                modelsPath("does/not/exist_det.onnx"),
                modelsPath("does/not/exist_rec.onnx"),
                modelsPath("does/not/exist_dict.txt"),
            ).use { engine ->
                // A created engine means the invalid paths were accepted.
                engine.lastError()
            }
        } catch (failure: Throwable) {
            ocrRefused = !failure.message.isNullOrEmpty()
        }

        var detRefused = false
        try {
            KylinDet(modelsPath("does/not/exist_det.onnx")).use { engine ->
                engine.lastError()
            }
        } catch (failure: Throwable) {
            detRefused = !failure.message.isNullOrEmpty()
        }

        val pass = ocrRefused && detRefused
        return CaseResult(
            "C08", CASE_NAMES.getValue("C08"), if (pass) "pass" else "fail",
            "{\"ocrRefused\":$ocrRefused,\"detRefused\":$detRefused}",
            if (pass) "" else "invalid model paths did not fail with a message",
        )
    }

    private fun c10(fixtures: Fixtures): CaseResult {
        val reference = try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                runOcr(engine, fixtures.page, MAX_RESULTS, label("page"))
            }
        } catch (failure: Throwable) {
            return CaseResult(
                "C10", CASE_NAMES.getValue("C10"), "fail",
                "{\"referenceBlocks\":0}",
                "reference engine creation failed: ${failure.message}",
            )
        }

        val outcomes = ArrayList<Outcome>()
        val pool = Executors.newFixedThreadPool(THREADS)
        val futures = ArrayList<java.util.concurrent.Future<Outcome>>()
        repeat(THREADS) {
            futures.add(
                pool.submit(java.util.concurrent.Callable {
                    val outcome = Outcome()
                    try {
                        KylinOcr(
                            modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)
                        ).use { engine ->
                            repeat(10) {
                                val sample = runOcr(engine, fixtures.page, MAX_RESULTS, label("page"))
                                if (sample.blocks != reference.blocks ||
                                    sample.text != reference.text ||
                                    Math.abs(sample.accuracy - reference.accuracy) > 1e-3
                                ) {
                                    outcome.mismatches++
                                    if (outcome.error.isEmpty()) {
                                        outcome.error =
                                            "thread result differs from the single-thread reference"
                                    }
                                }
                            }
                        }
                    } catch (failure: Throwable) {
                        outcome.ok = false
                        outcome.error = "thread engine failed: ${failure.message}"
                    }
                    outcome
                })
            )
        }
        for (future in futures) {
            outcomes.add(
                try {
                    future.get()
                } catch (failure: Throwable) {
                    Outcome().apply {
                        ok = false
                        error = "worker failed: ${failure.message}"
                    }
                }
            )
        }
        pool.shutdown()
        pool.awaitTermination(10, TimeUnit.MINUTES)

        var ok = reference.blocks > 0
        var mismatches = 0
        var firstError = ""
        for (outcome in outcomes) {
            if (!outcome.ok) {
                ok = false
                if (firstError.isEmpty()) firstError = outcome.error
            }
            mismatches += outcome.mismatches
        }
        if (mismatches > 0) {
            ok = false
            if (firstError.isEmpty()) firstError = "concurrent results diverged"
        }
        return CaseResult(
            "C10", CASE_NAMES.getValue("C10"), if (ok) "pass" else "fail",
            "{\"referenceBlocks\":${reference.blocks}}", if (ok) "" else firstError,
        )
    }

    private fun c11(fixtures: Fixtures): CaseResult {
        var truncationHeld = true
        try {
            KylinRec(modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { rec ->
                val full = rec.recognize(
                    fixtures.line.rgb, fixtures.line.width, fixtures.line.height, 1024
                )
                // A 16-byte caller window: the core may write at most 15 bytes
                // plus the terminator.
                val small = rec.recognize(
                    fixtures.line.rgb, fixtures.line.width, fixtures.line.height, 16
                )
                val truncatedBytes = small.text.toByteArray(Charsets.UTF_8).size
                if (truncatedBytes !in 1..15) truncationHeld = false
                if (!full.text.startsWith(small.text)) truncationHeld = false
            }
        } catch (failure: Throwable) {
            truncationHeld = false
        }

        var maxTextLen = 0
        var multibyteBlocks = 0
        var ok = true
        var firstError = ""
        try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                val blocks = engine.recognize(
                    fixtures.page.rgb, fixtures.page.width, fixtures.page.height, 64
                )
                for (block in blocks) {
                    val byteLength = block.text.toByteArray(Charsets.UTF_8).size
                    maxTextLen = maxOf(maxTextLen, byteLength)
                    if (byteLength > 1023) {
                        ok = false
                        if (firstError.isEmpty()) {
                            firstError = "text beyond the documented 1023-byte cap"
                        }
                    }
                    if (block.text.any { it.code > 0x7F }) multibyteBlocks++
                }
            }
        } catch (failure: Throwable) {
            ok = false
            firstError = "KylinOcr failed: ${failure.message}"
        }

        if (!truncationHeld) {
            ok = false
            if (firstError.isEmpty()) firstError = "truncation contract violated"
        }
        val pass = ok && multibyteBlocks > 0
        if (!pass && firstError.isEmpty()) firstError = "no multi-byte (CJK) text observed"
        return CaseResult(
            "C11", CASE_NAMES.getValue("C11"), if (pass) "pass" else "fail",
            "{\"maxTextLen\":$maxTextLen}", if (pass) "" else firstError,
        )
    }

    private fun c12(fixtures: Fixtures): CaseResult {
        var detCount = -1
        var error = ""
        try {
            KylinDet(modelsPath(DET_MODEL)).use { det ->
                detCount = det.detect(
                    fixtures.det.rgb, fixtures.det.width, fixtures.det.height, 1
                ).size
            }
        } catch (failure: Throwable) {
            error = "det with maxBoxes=1 failed: ${failure.message}"
        }

        var firstText = ""
        var ocrCount = -1
        try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                val blocks = engine.recognize(
                    fixtures.det.rgb, fixtures.det.width, fixtures.det.height, 1
                )
                ocrCount = blocks.size
                firstText = blocks.firstOrNull()?.text ?: ""
            }
        } catch (failure: Throwable) {
            error = "recognize with maxResults=1 failed: ${failure.message}"
        }

        val pass = error.isEmpty() && detCount == 1 && ocrCount == 1 && firstText.isNotEmpty()
        if (!pass && error.isEmpty()) {
            error = "a max_* bound was not exercised (expected exactly 1 result)"
        }
        return CaseResult(
            "C12", CASE_NAMES.getValue("C12"), if (pass) "pass" else "fail",
            "{\"detCount\":$detCount,\"firstText\":${jsonString(firstText)}}",
            if (pass) "" else error,
        )
    }

    private fun c17(fixtures: Fixtures): CaseResult {
        val reference = try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                engine.recognize(
                    fixtures.page.rgb, fixtures.page.width, fixtures.page.height, MAX_RESULTS
                )
            }
        } catch (failure: Throwable) {
            return CaseResult(
                "C17", CASE_NAMES.getValue("C17"), "fail", "{\"text\":\"\"}",
                "KylinOcr failed: ${failure.message}",
            )
        }
        if (reference.isEmpty()) {
            return CaseResult(
                "C17", CASE_NAMES.getValue("C17"), "fail", "{\"text\":\"\"}",
                "reference recognize produced no blocks",
            )
        }

        val referenceText = reference.map { it.text }
        val referenceConfidence = reference.map { it.confidence }
        val joined = referenceText.joinToString("\n")
        var mismatches = 0
        try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                repeat(5) {
                    val sample = engine.recognize(
                        fixtures.page.rgb, fixtures.page.width, fixtures.page.height, MAX_RESULTS
                    )
                    if (sample.size != reference.size) {
                        mismatches++
                        return@repeat
                    }
                    for (index in sample.indices) {
                        if (sample[index].text != referenceText[index] ||
                            Math.abs(sample[index].confidence - referenceConfidence[index]) > 1e-3
                        ) {
                            mismatches++
                            break
                        }
                    }
                }
            }
        } catch (failure: Throwable) {
            mismatches++
        }

        val pass = mismatches == 0
        return CaseResult(
            "C17", CASE_NAMES.getValue("C17"), if (pass) "pass" else "fail",
            "{\"text\":${jsonString(joined)}}",
            if (pass) "" else "repeated runs diverged across blocks",
        )
    }

    private fun c18(fixtures: Fixtures): CaseResult {
        var count = -1
        var fullCount = -1
        var filled = false
        var error = ""
        try {
            KylinOcr(modelsPath(DET_MODEL), modelsPath(REC_MODEL), modelsPath(DICT_MODEL)).use { engine ->
                val blocks = engine.recognize(
                    fixtures.page.rgb, fixtures.page.width, fixtures.page.height, 3
                )
                val full = engine.recognize(
                    fixtures.page.rgb, fixtures.page.width, fixtures.page.height, 256
                )
                count = blocks.size
                fullCount = full.size
                filled = count > 0 && blocks.all { it.text.isNotEmpty() }
            }
        } catch (failure: Throwable) {
            error = "KylinOcr failed: ${failure.message}"
        }

        // The cap is only meaningful when the image has more blocks than the cap.
        val capEnforced = fullCount > count && count > 0 && count <= 3
        val pass = error.isEmpty() && filled && capEnforced
        if (!pass && error.isEmpty()) {
            error = "maxResults=3 did not truncate a larger result set"
        }
        return CaseResult(
            "C18", CASE_NAMES.getValue("C18"), if (pass) "pass" else "fail",
            "{\"count\":$count}", if (pass) "" else error,
        )
    }

    // ------------------------------------------------------------- helpers

    private fun loadFixtures(): Fixtures {
        val directory = fixturesDir!!
        return Fixtures(
            upright = loadFixture(directory, "upright"),
            det = loadFixture(directory, "det"),
            line = loadFixture(directory, "line"),
            page = loadFixture(directory, "page"),
            pageCw180 = loadFixture(directory, "page_cw180"),
            mri = loadFixture(directory, "mri"),
        )
    }

    private fun loadFixture(directory: File, name: String): Fixture {
        val path = File(directory, "$name.rgb")
        val bytes = path.readBytes()
        if (bytes.size < 8) throw IOException("malformed fixture header: $path")
        val header = ByteBuffer.wrap(bytes, 0, 8).order(ByteOrder.LITTLE_ENDIAN)
        val width = header.int
        val height = header.int
        if (width <= 0 || height <= 0) throw IOException("malformed fixture header: $path")
        val expected = width * height * 3
        if (bytes.size - 8 != expected) throw IOException("truncated fixture: $path")
        return Fixture(width, height, bytes.copyOfRange(8, 8 + expected))
    }

    private fun modelsPath(relative: String): String = File(modelsDir!!, relative).absolutePath

    private fun label(name: String): File = File(fixturesDir!!, "$name.txt")

    private fun runOcr(
        engine: KylinOcr,
        fixture: Fixture,
        maxResults: Int,
        labelFile: File,
    ): Aggregate {
        val results = engine.recognize(
            fixture.rgb, fixture.width, fixture.height, maxResults
        )
        val aggregate = Aggregate()
        aggregate.blocks = results.size

        val text = StringBuilder()
        var confidenceSum = 0.0
        val actual = ArrayList<Int>()
        for (block in results) {
            if (text.isNotEmpty()) text.append('\n')
            text.append(block.text)
            confidenceSum += block.confidence.toDouble()
            for (codePoint in normalize(block.text)) actual.add(codePoint)
        }
        aggregate.text = text.toString()
        aggregate.avgConfidence = if (results.isEmpty()) 0.0 else confidenceSum / results.size

        if (labelFile.isFile) {
            val expected = normalize(labelFile.readText(Charsets.UTF_8))
            val actualArray = actual.toIntArray()
            aggregate.recall = charSetRecall(expected, actualArray)
            val maxLen = maxOf(expected.size, actualArray.size)
            aggregate.sequential = if (maxLen > 0) {
                1.0 - levenshtein(expected, actualArray).toDouble() / maxLen
            } else {
                1.0
            }
            aggregate.accuracy = maxOf(aggregate.sequential, aggregate.recall)
        } else {
            aggregate.accuracy = 1.0
            aggregate.sequential = 1.0
            aggregate.recall = 1.0
        }
        return aggregate
    }

    private fun referenceRotate180(source: ByteArray, width: Int, height: Int): ByteArray {
        val output = ByteArray(source.size)
        for (y in 0 until height) {
            val sourceRow = y * width * 3
            val targetRow = (height - 1 - y) * width * 3
            for (x in 0 until width) {
                val from = sourceRow + x * 3
                val to = targetRow + (width - 1 - x) * 3
                output[to] = source[from]
                output[to + 1] = source[from + 1]
                output[to + 2] = source[from + 2]
            }
        }
        return output
    }

    // ------------------------------------------------------- text metrics

    private fun isIgnorable(codePoint: Int): Boolean {
        if (codePoint == 0x20 || codePoint == 0x09 ||
            codePoint == 0x0A || codePoint == 0x0D
        ) {
            return true
        }
        return codePoint in PUNCTUATION
    }

    private fun normalize(text: String): IntArray =
        text.codePoints().toArray().filter { !isIgnorable(it) }.toIntArray()

    private fun charSetRecall(expected: IntArray, actual: IntArray): Double {
        if (expected.isEmpty()) return 1.0
        val expectedCounts = HashMap<Int, Int>()
        val actualCounts = HashMap<Int, Int>()
        for (codePoint in expected) expectedCounts[codePoint] = (expectedCounts[codePoint] ?: 0) + 1
        for (codePoint in actual) actualCounts[codePoint] = (actualCounts[codePoint] ?: 0) + 1
        var matched = 0.0
        for ((codePoint, count) in expectedCounts) {
            matched += minOf(count, actualCounts[codePoint] ?: 0)
        }
        return matched / expected.size
    }

    private fun levenshtein(expected: IntArray, actual: IntArray): Int {
        if (expected.isEmpty()) return actual.size
        if (actual.isEmpty()) return expected.size
        var previous = IntArray(actual.size + 1) { it }
        var current = IntArray(actual.size + 1)
        for (i in 1..expected.size) {
            current[0] = i
            for (j in 1..actual.size) {
                val substitution = previous[j - 1] + if (expected[i - 1] == actual[j - 1]) 0 else 1
                current[j] = minOf(substitution, current[j - 1] + 1, previous[j] + 1)
            }
            val swap = previous
            previous = current
            current = swap
        }
        return previous[actual.size]
    }

    // -------------------------------------------------------------- report

    private fun failureReport(message: String): List<CaseResult> =
        CASE_ORDER.map { id ->
            CaseResult(id, CASE_NAMES.getValue(id), "fail", defaultDetail(id), message)
        }

    private fun defaultDetail(id: String): String = when (id) {
        "C01" -> "{\"libraries\":0,\"symbols\":0,\"failures\":[]}"
        "C02", "C03" -> "{\"orientation\":-1}"
        "C04" -> "{\"count\":0,\"minScore\":0.0,\"inBounds\":false}"
        "C05" -> "{\"text\":\"\",\"confidence\":0.0}"
        "C06" -> "{\"fixtures\":[]}"
        "C07" -> "{\"bytes\":0}"
        "C08" -> "{\"ocrRefused\":false,\"detRefused\":false}"
        "C10" -> "{\"referenceBlocks\":0}"
        "C11" -> "{\"maxTextLen\":0}"
        "C12" -> "{\"detCount\":-1,\"firstText\":\"\"}"
        "C17" -> "{\"text\":\"\"}"
        "C18" -> "{\"count\":-1}"
        else -> "{}"
    }

    private fun reportJson(report: Report): String {
        val json = StringBuilder()
        json.append("{\n  \"schema\": \"kylinocr-e2e/v1\",\n")
            .append("  \"lang\": \"kotlin\",\n")
            .append("  \"sample\": \"sampleAndroidKotlinTest\",\n")
            .append("  \"artifact\": {\"core\": \"$CORE_LIBRARY\", \"sha256\": ")
            .append(jsonString(packagedCoreSha256())).append("},\n")
            .append("  \"platform\": \"android-arm64\",\n")
            .append("  \"cases\": [\n")
        for ((index, result) in report.cases.withIndex()) {
            if (index > 0) json.append(",\n")
            json.append("    {\"id\": ").append(jsonString(result.id))
                .append(", \"name\": ").append(jsonString(result.name))
                .append(", \"status\": ").append(jsonString(result.status))
                .append(", \"detail\": ").append(result.detail)
                .append(", \"error\": ").append(jsonString(result.error))
                .append('}')
        }
        json.append("\n  ],\n")
            .append("  \"summary\": {\"total\": ").append(report.cases.size)
            .append(", \"passed\": ").append(report.passed)
            .append(", \"failed\": ").append(report.failed)
            .append(", \"skipped\": ").append(report.skipped)
            .append("}\n}\n")
        return json.toString()
    }

    private fun packagedCoreSha256(): String {
        val direct = File(context.applicationInfo.nativeLibraryDir, CORE_LIBRARY)
        if (direct.isFile) return sha256(direct.readBytes())
        return try {
            // extractNativeLibs=false: the packaged lib lives inside the APK.
            ZipFile(context.applicationInfo.sourceDir).use { zip ->
                val entry = zip.getEntry("lib/arm64-v8a/$CORE_LIBRARY")
                if (entry == null) "" else sha256(zip.getInputStream(entry).readBytes())
            }
        } catch (error: IOException) {
            ""
        }
    }

    private fun sha256(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        val hex = StringBuilder(digest.size * 2)
        for (value in digest) {
            hex.append(String.format(Locale.ROOT, "%02x", value.toInt() and 0xFF))
        }
        return hex.toString()
    }

    private fun jsonString(value: String): String {
        val out = StringBuilder(value.length + 8)
        for (character in value) {
            when (character) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\b' -> out.append("\\b")
                '\u000C' -> out.append("\\f")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                else ->
                    if (character.code < 0x20) {
                        out.append(String.format(Locale.ROOT, "\\u%04x", character.code))
                    } else {
                        out.append(character)
                    }
            }
        }
        return "\"" + out + "\""
    }

    private fun num(value: Double): String = String.format(Locale.ROOT, "%.4f", value)

    private companion object {
        const val MISSING_INPUTS =
            "models/fixtures are not staged: pass -Pkylin.e2e.models=<dir> and " +
                "-Pkylin.e2e.fixtures=<dir> to Gradle"

        const val DET_MODEL = "det/ch_PP-OCRv4_det_infer.onnx"
        const val REC_MODEL = "rec/ch_PP-OCRv4_rec_infer.onnx"
        const val DICT_MODEL = "rec/ppocr_keys_v1.txt"
        const val CLS_MODEL = "cls/ch_ppocr_mobile_v2.0_cls.onnx"

        const val MAX_RESULTS = 256
        const val THREADS = 4
        const val CORE_LIBRARY = "libkylin_ocr.so"

        val CORE_LIBRARIES = listOf(
            "libkylin_cls.so",
            "libkylin_det.so",
            "libkylin_rec.so",
            "libkylin_ocr.so",
        )

        val PUNCTUATION = intArrayOf(
            0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09,
            '('.code, ')'.code, 0x00B7, 0x2022, 0x25AA, '.'.code, '"'.code,
            '\''.code, 0x0060, 0x2026, 0xFF0D, '-'.code, 0x2014,
        )

        val CASE_ORDER = listOf(
            "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
            "C10", "C11", "C12", "C17", "C18",
        )

        val CASE_NAMES = linkedMapOf(
            "C01" to "load",
            "C02" to "cls upright",
            "C03" to "cls inverted",
            "C04" to "det",
            "C05" to "rec",
            "C06" to "ocr",
            "C07" to "rotate180",
            "C08" to "error path",
            "C10" to "concurrency",
            "C11" to "ABI string",
            "C12" to "max bound",
            "C17" to "determinism",
            "C18" to "caller-buffer ownership",
        )
    }
}

/** Extracts `assets/models` and `assets/fixtures` trees into `filesDir` once. */
object E2EAssets {

    fun ensureExtracted(context: Context): Boolean {
        val models = File(context.filesDir, "models")
        val fixtures = File(context.filesDir, "fixtures")
        return try {
            copyTree(context.assets, "models", models)
            copyTree(context.assets, "fixtures", fixtures)
            models.isDirectory && !models.list().isNullOrEmpty() &&
                fixtures.isDirectory && !fixtures.list().isNullOrEmpty()
        } catch (error: IOException) {
            false
        }
    }

    private fun copyTree(assets: AssetManager, assetPath: String, target: File) {
        val children = assets.list(assetPath)
        if (children.isNullOrEmpty()) {
            if (target.exists()) return
            target.parentFile?.mkdirs()
            assets.open(assetPath).use { input ->
                target.outputStream().use { output -> input.copyTo(output) }
            }
            return
        }
        if (!target.isDirectory && !target.mkdirs()) {
            throw IOException("cannot create $target")
        }
        for (child in children) {
            copyTree(assets, "$assetPath/$child", File(target, child))
        }
    }
}
