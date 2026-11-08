package tech.kylinlab.kylin.ocr

/**
 * Thrown when a KylinOCR native call fails.
 *
 * The message is the core's own last-error string
 * (`kylin_*_last_error_message()`), so a missing model, a malformed dictionary
 * or a failed native load is never reported as "no text found".
 */
class KylinOcrException(message: String) : RuntimeException(message)
