package tech.kylinlab.kylin.ocr

import android.graphics.Bitmap

/**
 * Text detector — thin binding over `KylinDet*` from kylin_det.h.
 */
class KylinDet(modelPath: String) : AutoCloseable {

    private var handle: Long = KylinNative.detCreate(modelPath)

    init {
        if (handle == 0L) {
            throw KylinOcrException(KylinNative.detLastError())
        }
    }

    fun detect(
        rgb: ByteArray,
        width: Int,
        height: Int,
        maxBoxes: Int = DEFAULT_MAX_BOXES,
    ): List<KylinTextBox> {
        requireOpen()
        require(maxBoxes > 0) { "maxBoxes must be positive (got $maxBoxes)" }

        val flat = KylinNative.detDetect(handle, rgb, width, height, maxBoxes)
            ?: throw KylinOcrException(KylinNative.detLastError())

        val boxes = ArrayList<KylinTextBox>(flat.size / FLOATS_PER_BOX)
        var i = 0
        while (i + FLOATS_PER_BOX <= flat.size) {
            // Flat layout: x0,y0,x1,y1,x2,y2,x3,y3,score
            boxes.add(
                KylinTextBox(
                    floatArrayOf(flat[i], flat[i + 2], flat[i + 4], flat[i + 6]),
                    floatArrayOf(flat[i + 1], flat[i + 3], flat[i + 5], flat[i + 7]),
                    flat[i + 8],
                )
            )
            i += FLOATS_PER_BOX
        }
        return boxes
    }

    fun detect(image: KylinImage, maxBoxes: Int = DEFAULT_MAX_BOXES): List<KylinTextBox> =
        detect(image.rgb, image.width, image.height, maxBoxes)

    fun detect(bitmap: Bitmap, maxBoxes: Int = DEFAULT_MAX_BOXES): List<KylinTextBox> =
        detect(KylinImage.fromBitmap(bitmap), maxBoxes)

    fun lastError(): String = KylinNative.detLastError()

    override fun close() {
        if (handle != 0L) {
            KylinNative.detDestroy(handle)
            handle = 0L
        }
    }

    private fun requireOpen() {
        if (handle == 0L) throw KylinOcrException("det engine is closed")
    }

    private companion object {
        const val DEFAULT_MAX_BOXES = 256
        const val FLOATS_PER_BOX = 9
    }
}
