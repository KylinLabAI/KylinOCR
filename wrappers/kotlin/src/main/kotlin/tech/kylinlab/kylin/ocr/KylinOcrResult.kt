package tech.kylinlab.kylin.ocr

/**
 * One combined OCR result — mirror of the C `KylinOcrResult`.
 *
 * [box] holds the 4 corner points as 8 floats (x0,y0 … x3,y3); [text] is the
 * UTF-8 string decoded from the core's authoritative `text_len`.
 */
class KylinOcrResult(
    val box: FloatArray,
    val text: String,
    val confidence: Float,
) {

    init {
        require(box.size == 8) { "an OCR box has 8 floats (got ${box.size})" }
    }
}
