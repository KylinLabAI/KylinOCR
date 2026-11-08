package tech.kylinlab.kylin.ocr

import android.graphics.Bitmap

/**
 * Single-line text recognizer — thin binding over `KylinRec*` from kylin_rec.h.
 */
class KylinRec(modelPath: String, dictPath: String) : AutoCloseable {

    /** Recognized text plus the average confidence. */
    class Result(val text: String, val confidence: Float)

    private var handle: Long = KylinNative.recCreate(modelPath, dictPath)

    init {
        if (handle == 0L) {
            throw KylinOcrException(KylinNative.recLastError())
        }
    }

    fun recognize(
        rgb: ByteArray,
        width: Int,
        height: Int,
        outCapacity: Int = DEFAULT_CAPACITY,
    ): Result {
        requireOpen()
        require(outCapacity > 0) { "outCapacity must be positive (got $outCapacity)" }

        val confidence = FloatArray(1)
        val text = KylinNative.recRecognize(
            handle, rgb, width, height, outCapacity, confidence
        ) ?: throw KylinOcrException(KylinNative.recLastError())

        return Result(text, confidence[0])
    }

    fun recognize(image: KylinImage, outCapacity: Int = DEFAULT_CAPACITY): Result =
        recognize(image.rgb, image.width, image.height, outCapacity)

    fun recognize(bitmap: Bitmap, outCapacity: Int = DEFAULT_CAPACITY): Result =
        recognize(KylinImage.fromBitmap(bitmap), outCapacity)

    fun lastError(): String = KylinNative.recLastError()

    override fun close() {
        if (handle != 0L) {
            KylinNative.recDestroy(handle)
            handle = 0L
        }
    }

    private fun requireOpen() {
        if (handle == 0L) throw KylinOcrException("rec engine is closed")
    }

    private companion object {
        const val DEFAULT_CAPACITY = 1024
    }
}
