package tech.kylinlab.kylin.ocr

/**
 * The only JNI surface of this binding — one function per C ABI symbol.
 *
 * `System.loadLibrary` happens exactly once, here. There is no pure-Kotlin
 * fallback: if the native library is absent, class initialization fails and
 * every engine constructor fails loudly.
 *
 * Buffers are raw RGB HWC uint8 (`width * height * 3`); no Bitmap crosses the
 * boundary.
 */
internal object KylinNative {

    init {
        System.loadLibrary("kylin_ocr_jni")
    }

    // cls — kylin_cls.h
    external fun clsCreate(modelPath: String): Long
    external fun clsClassify(handle: Long, rgb: ByteArray, width: Int, height: Int): Int
    external fun clsDestroy(handle: Long)
    external fun clsLastError(): String

    // det — kylin_det.h
    external fun detCreate(modelPath: String): Long
    /** Null on error; otherwise `count * 9` floats (x0,y0 … x3,y3,score). */
    external fun detDetect(
        handle: Long,
        rgb: ByteArray,
        width: Int,
        height: Int,
        maxBoxes: Int,
    ): FloatArray?
    external fun detDestroy(handle: Long)
    external fun detLastError(): String

    // rec — kylin_rec.h
    external fun recCreate(modelPath: String, dictPath: String): Long
    /** Null on error; `conf[0]` receives the average confidence. */
    external fun recRecognize(
        handle: Long,
        rgb: ByteArray,
        width: Int,
        height: Int,
        outCapacity: Int,
        conf: FloatArray,
    ): String?
    external fun recDestroy(handle: Long)
    external fun recLastError(): String

    // ocr — kylin_ocr.h
    external fun ocrCreate(detModelPath: String, recModelPath: String, dictPath: String): Long
    /** Result count (>= 0), or -1 on error. */
    external fun ocrRecognize(
        handle: Long,
        rgb: ByteArray,
        width: Int,
        height: Int,
        maxResults: Int,
        outTexts: Array<String?>,
        outBoxes: FloatArray,
        outConf: FloatArray,
    ): Int
    external fun ocrDestroy(handle: Long)
    external fun ocrLastError(): String

    // rotation — kylin_image_rotate180
    external fun rotate180(rgb: ByteArray, width: Int, height: Int): ByteArray

    // generic facade — kylin_ocr_facade.h
    external fun facadeCatalog(): Array<String>
    external fun facadeCreate(type: String, implementationId: String): Long
    external fun facadeRecognize(
        handle: Long,
        rgb: ByteArray,
        width: Int,
        height: Int,
        maxBlocks: Int,
    ): Array<String>
    external fun facadeDestroy(handle: Long)
    external fun facadeLastError(): String
}
