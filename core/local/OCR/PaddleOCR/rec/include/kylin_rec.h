// kylin_rec.h — text recognition C API (cross-platform).
//
// PaddleOCR rec model (SVTR-LCNet / PP-LCNetV3): recognizes text from
// a text region image. Part of the PaddleOCR pipeline (det + rec).
//
// rec relies on det: det detects text boxes, then each box is cropped
// and sent to rec for recognition. rec is NOT designed to process
// full multi-line images.
//
// The shared C++ implementation (kylin_rec.cpp) uses ONNX Runtime
// with CTC greedy decoding.
#pragma once

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

/// Opaque handle to a rec engine instance.
typedef struct KylinRec KylinRec;

/// Create a rec engine.
/// @param model_path Path to the ONNX rec model file (e.g. ch_PP-OCRv4_rec_infer.onnx).
/// @param dict_path Path to the dictionary file (one character per line, UTF-8).
/// @return Engine handle, or NULL on failure.
KylinRec* kylin_rec_create(const char* model_path, const char* dict_path);

/// Recognize text in an image region.
/// @param handle Engine handle from kylin_rec_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @param out_text Output buffer for recognized text (null-terminated, UTF-8).
/// @param out_text_size Size of out_text buffer in bytes.
/// @param out_confidence Output: average confidence (0.0–1.0), may be NULL.
/// @return 0 on success, -1 on error.
int kylin_rec_recognize(KylinRec* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          char* out_text, int out_text_size,
                          float* out_confidence);

/// Destroy a rec engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void kylin_rec_destroy(KylinRec* handle);

/// Returns the last error message for this module (thread-local).
/// @return UTF-8, NUL-terminated message, or "" if no error since last reset.
const char* kylin_rec_last_error_message(void);

#ifdef __cplusplus
}
#endif
