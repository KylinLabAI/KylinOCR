package tech.kylinlab.kylin.ocr

import android.graphics.Bitmap
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * An RGB HWC uint8 image — the ABI's native input format.
 *
 * Rotation is core compute: [rotate180] calls `kylin_image_rotate180` and never
 * reimplements the transform.
 */
class KylinImage(
    val rgb: ByteArray,
    val width: Int,
    val height: Int,
) {

    init {
        require(width > 0 && height > 0) {
            "image dimensions must be positive: ${width}x$height"
        }
        require(rgb.size == width * height * 3) {
            "RGB buffer must be width*height*3 = ${width * height * 3} bytes, got ${rgb.size}"
        }
    }

    /** 180° rotation, performed by the native core. */
    fun rotate180(): KylinImage {
        val rotated = KylinNative.rotate180(rgb, width, height)
        if (rotated.size != rgb.size) {
            throw KylinOcrException(KylinNative.ocrLastError())
        }
        return KylinImage(rotated, width, height)
    }

    companion object {

        fun fromRgb(rgb: ByteArray, width: Int, height: Int): KylinImage =
            KylinImage(rgb, width, height)

        /**
         * Converts an Android Bitmap to RGB HWC with a single bulk
         * `copyPixelsToBuffer` — no `getPixel` loop.
         */
        fun fromBitmap(bitmap: Bitmap): KylinImage {
            val source = if (bitmap.config == Bitmap.Config.ARGB_8888) {
                bitmap
            } else {
                bitmap.copy(Bitmap.Config.ARGB_8888, false)
                    ?: throw IllegalArgumentException("cannot convert bitmap to ARGB_8888")
            }

            val buffer = ByteBuffer.allocate(source.byteCount).order(ByteOrder.nativeOrder())
            source.copyPixelsToBuffer(buffer)

            // ARGB_8888 pixels are RGBA in memory; strip the alpha byte.
            val rgba = buffer.array()
            val rgb = ByteArray(source.width * source.height * 3)
            var from = 0
            var to = 0
            while (from + 2 < rgba.size) {
                rgb[to] = rgba[from]
                rgb[to + 1] = rgba[from + 1]
                rgb[to + 2] = rgba[from + 2]
                from += 4
                to += 3
            }
            return KylinImage(rgb, source.width, source.height)
        }
    }
}
