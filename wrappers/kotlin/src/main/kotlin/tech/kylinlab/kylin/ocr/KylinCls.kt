package tech.kylinlab.kylin.ocr

import android.graphics.Bitmap

/**
 * Direction classifier — thin binding over `KylinCls*` from kylin_cls.h.
 *
 * Returns 0 for upright (0°) and 1 for upside-down (180°). Rotation itself is
 * done by [KylinImage.rotate180] (core compute).
 */
class KylinCls(modelPath: String) : AutoCloseable {

    private var handle: Long = KylinNative.clsCreate(modelPath)

    init {
        if (handle == 0L) {
            throw KylinOcrException(KylinNative.clsLastError())
        }
    }

    fun classify(rgb: ByteArray, width: Int, height: Int): Int {
        requireOpen()
        val orientation = KylinNative.clsClassify(handle, rgb, width, height)
        if (orientation < 0) {
            throw KylinOcrException(KylinNative.clsLastError())
        }
        return orientation
    }

    fun classify(image: KylinImage): Int = classify(image.rgb, image.width, image.height)

    fun classify(bitmap: Bitmap): Int = classify(KylinImage.fromBitmap(bitmap))

    fun lastError(): String = KylinNative.clsLastError()

    override fun close() {
        if (handle != 0L) {
            KylinNative.clsDestroy(handle)
            handle = 0L
        }
    }

    private fun requireOpen() {
        if (handle == 0L) throw KylinOcrException("cls engine is closed")
    }
}
