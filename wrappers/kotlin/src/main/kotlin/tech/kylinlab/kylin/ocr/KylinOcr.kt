package tech.kylinlab.kylin.ocr

import android.graphics.Bitmap

/**
 * Combined det + rec pipeline — thin binding over `KylinOcr*` from kylin_ocr.h.
 *
 * The whole pipeline (detect → crop → recognize) runs in the native core; this
 * class only marshals buffers and result arrays.
 */
class KylinOcr(
    detModelPath: String,
    recModelPath: String,
    dictPath: String,
) : AutoCloseable {

    private var handle: Long = KylinNative.ocrCreate(detModelPath, recModelPath, dictPath)

    init {
        if (handle == 0L) {
            throw KylinOcrException(KylinNative.ocrLastError())
        }
    }

    fun recognize(
        rgb: ByteArray,
        width: Int,
        height: Int,
        maxResults: Int = DEFAULT_MAX_RESULTS,
    ): List<KylinOcrResult> {
        requireOpen()
        require(maxResults > 0) { "maxResults must be positive (got $maxResults)" }

        val texts = arrayOfNulls<String>(maxResults)
        val boxes = FloatArray(maxResults * BOX_FLOATS)
        val confidences = FloatArray(maxResults)

        val count = KylinNative.ocrRecognize(
            handle, rgb, width, height, maxResults, texts, boxes, confidences
        )
        if (count < 0) {
            throw KylinOcrException(KylinNative.ocrLastError())
        }

        val results = ArrayList<KylinOcrResult>(count)
        for (i in 0 until count) {
            val offset = i * BOX_FLOATS
            results.add(
                KylinOcrResult(
                    boxes.copyOfRange(offset, offset + BOX_FLOATS),
                    texts[i] ?: "",
                    confidences[i],
                )
            )
        }
        return results
    }

    fun recognize(image: KylinImage, maxResults: Int = DEFAULT_MAX_RESULTS): List<KylinOcrResult> =
        recognize(image.rgb, image.width, image.height, maxResults)

    fun recognize(bitmap: Bitmap, maxResults: Int = DEFAULT_MAX_RESULTS): List<KylinOcrResult> =
        recognize(KylinImage.fromBitmap(bitmap), maxResults)

    fun lastError(): String = KylinNative.ocrLastError()

    override fun close() {
        if (handle != 0L) {
            KylinNative.ocrDestroy(handle)
            handle = 0L
        }
    }

    private fun requireOpen() {
        if (handle == 0L) throw KylinOcrException("ocr engine is closed")
    }

    private companion object {
        const val DEFAULT_MAX_RESULTS = 256
        const val BOX_FLOATS = 8
    }
}
