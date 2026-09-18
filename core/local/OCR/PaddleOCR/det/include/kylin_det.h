// kylin_det.h — text detection C API (cross-platform).
//
// PaddleOCR det model (DB — Differentiable Binarization): detects text
// regions in an image and returns quadrilateral bounding boxes.
//
// This is the first step of the OCR pipeline: det detects text boxes,
// then each box is cropped and sent to rec for text recognition.
// Without det, rec cannot process full images (it only works on
// single-line text crops).
//
// The shared C++ implementation (kylin_det.cpp) uses ONNX Runtime.
// Postprocessing (threshold + connected components + minAreaRect + unclip)
// is implemented in pure C++ without OpenCV.
#pragma once

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

/// A detected text box — 4 corner points + confidence score.
/// Points are ordered clockwise: top-left, top-right, bottom-right, bottom-left.
typedef struct {
    float x[4];   // x coordinates of 4 corners
    float y[4];   // y coordinates of 4 corners
    float score;  // detection confidence (0.0–1.0)
} KylinTextBox;

/// Opaque handle to a det engine instance.
typedef struct KylinDet KylinDet;

/// Create a det engine.
/// @param model_path Path to the ONNX det model file
///                   (e.g. ch_PP-OCRv4_det_infer.onnx).
/// @return Engine handle, or NULL on failure.
KylinDet* kylin_det_create(const char* model_path);

/// Detect text regions in an image.
/// @param handle Engine handle from kylin_det_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @param out_boxes Output array for detected text boxes (caller-allocated).
/// @param max_boxes Maximum number of boxes that out_boxes can hold.
/// @param out_count Output: actual number of boxes detected.
/// @return 0 on success, -1 on error.
int kylin_det_detect(KylinDet* handle,
                       const uint8_t* rgb_data,
                       int width, int height,
                       KylinTextBox* out_boxes, int max_boxes,
                       int* out_count);

/// Destroy a det engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void kylin_det_destroy(KylinDet* handle);

/// Returns the last error message for this module (thread-local).
/// @return UTF-8, NUL-terminated message, or "" if no error since last reset.
const char* kylin_det_last_error_message(void);

#ifdef __cplusplus
}
#endif
