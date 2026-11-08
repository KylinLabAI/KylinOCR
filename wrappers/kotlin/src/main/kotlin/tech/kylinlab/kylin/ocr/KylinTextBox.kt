package tech.kylinlab.kylin.ocr

/**
 * One detected text box — mirror of the C `KylinTextBox`.
 *
 * Corners are clockwise from top-left: top-left, top-right, bottom-right,
 * bottom-left.
 */
class KylinTextBox(
    val x: FloatArray,
    val y: FloatArray,
    val score: Float,
) {

    init {
        require(x.size == 4 && y.size == 4) {
            "a text box has exactly 4 corners (got x=${x.size}, y=${y.size})"
        }
    }
}
