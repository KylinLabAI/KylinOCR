// kylin_ocr.h — combined OCR pipeline C API (det + rec).
//
// Orchestrates the full PaddleOCR pipeline: text detection (det) →
// crop text regions → text recognition (rec). Returns combined results
// with text content, bounding box, and recognition confidence.
//
// This is the standard PaddleOCR flow:
//   1. Det detects text boxes on the image
//   2. Each text box is cropped from the original image
//   3. Rec recognizes text in each crop
//   4. Results are combined: {box + text + confidence}
//
// The combined pipeline is used as the Android PaddleOCR fallback engine
// (for Xiaomi/OPPO/vivo devices without HMS or GMS) and will be reused by
// HarmonyOS NEXT HAP in the future.
//
// Note: cls (global rotation detection) should be applied BEFORE calling
// this pipeline. See RotationDetect/PaddleDetect/cls/ for the cls API.
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/// A single OCR result: text + bounding box + confidence.
/// The box is 4 corner points (8 floats), ordered clockwise from top-left:
///   (x0,y0) = top-left, (x1,y1) = top-right,
///   (x2,y2) = bottom-right, (x3,y3) = bottom-left
//
// ABI contract (kylin-sdk-architecture.md §2.2): strings are UTF-8 + length.
// `text` is a fixed 1024-byte field holding UTF-8 bytes; `text_len` is the
// AUTHORITATIVE byte length (excluding any NUL). Consumers MUST read exactly
// `text_len` bytes and MUST NOT rely on NUL termination, which is provided only
// as a convenience. `text_len` is capped at 1023; longer single-line blocks are
// truncated at the buffer boundary (a documented limit, not silent loss of
// box/confidence).
typedef struct {
    float box[8];       // 4 points: x0,y0,x1,y1,x2,y2,x3,y3
    int   text_len;     // UTF-8 byte length of `text` (authoritative; <= 1023)
    char  text[1024];   // recognized text (UTF-8; NUL is a convenience, not authoritative)
    float confidence;    // recognition confidence (0.0–1.0)
} KylinOcrResult;

/// Opaque handle to a combined OCR engine instance (det + rec).
typedef struct KylinOcr KylinOcr;

/// Create a combined OCR engine.
/// @param det_model_path Path to the ONNX det model file.
/// @param rec_model_path Path to the ONNX rec model file.
/// @param dict_path Path to the rec dictionary file (ppocr_keys_v1.txt).
/// @return Engine handle, or NULL on failure.
KylinOcr* kylin_ocr_create(const char* det_model_path,
                                const char* rec_model_path,
                                const char* dict_path);

/// Recognize text in an image using the full det + rec pipeline.
/// @param handle Engine handle from kylin_ocr_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @param out_results Output array for OCR results (caller-allocated).
/// @param max_results Maximum number of results that out_results can hold.
/// @param out_count Output: actual number of results.
/// @return 0 on success, -1 on error.
int kylin_ocr_recognize(KylinOcr* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          KylinOcrResult* out_results, int max_results,
                          int* out_count);

/// Destroy a combined OCR engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void kylin_ocr_destroy(KylinOcr* handle);

/// Rotate an RGB HWC image 180° (used when cls reports upside-down).
///
/// This is core compute (kylin-sdk-architecture.md: "all computation lives in
/// core") — wrappers MUST delegate rotation here rather than reimplementing it.
/// @param src_rgb Source RGB HWC uint8 (width * height * 3 bytes).
/// @param width  Image width in pixels.
/// @param height Image height in pixels.
/// @param out_rgb Caller-allocated buffer of width * height * 3 bytes.
void kylin_image_rotate180(const uint8_t* src_rgb, int width, int height,
                           uint8_t* out_rgb);

/// Returns the last error message for this module (thread-local).
/// @return UTF-8, NUL-terminated message, or "" if no error since last reset.
const char* kylin_ocr_last_error_message(void);

/// Returns the frozen ABI major version of this library (currently 1).
/// Callers may assert it at load time to detect a wrong-version core. The
/// value is single-sourced from KYLIN_ABI_VERSION_MAJOR in
/// kylin/common/kylin_abi.h, which also carries the full contract
/// (versioning, threading, NULL-handle and string rules).
int kylin_ocr_abi_version(void);

/// Clears this module's thread-local last-error buffer, so a caller can
/// bracket a call and test whether it failed on this thread. Contract:
/// kylin/common/kylin_abi.h.
void kylin_ocr_reset_last_error(void);

#ifdef __cplusplus
}
#endif
