// sancask_ocr.h — combined OCR pipeline C API (det + rec).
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

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

/// A single OCR result: text + bounding box + confidence.
/// The box is 4 corner points (8 floats), ordered clockwise from top-left:
///   (x0,y0) = top-left, (x1,y1) = top-right,
///   (x2,y2) = bottom-right, (x3,y3) = bottom-left
typedef struct {
    float box[8];       // 4 points: x0,y0,x1,y1,x2,y2,x3,y3
    char  text[1024];   // recognized text (UTF-8, null-terminated)
    float confidence;    // recognition confidence (0.0–1.0)
} SancaskOcrResult;

/// Opaque handle to a combined OCR engine instance (det + rec).
typedef struct SancaskOcr SancaskOcr;

/// Create a combined OCR engine.
/// @param det_model_path Path to the ONNX det model file.
/// @param rec_model_path Path to the ONNX rec model file.
/// @param dict_path Path to the rec dictionary file (ppocr_keys_v1.txt).
/// @return Engine handle, or NULL on failure.
SancaskOcr* sancask_ocr_create(const char* det_model_path,
                                const char* rec_model_path,
                                const char* dict_path);

/// Recognize text in an image using the full det + rec pipeline.
/// @param handle Engine handle from sancask_ocr_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @param out_results Output array for OCR results (caller-allocated).
/// @param max_results Maximum number of results that out_results can hold.
/// @param out_count Output: actual number of results.
/// @return 0 on success, -1 on error.
int sancask_ocr_recognize(SancaskOcr* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          SancaskOcrResult* out_results, int max_results,
                          int* out_count);

/// Destroy a combined OCR engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void sancask_ocr_destroy(SancaskOcr* handle);

#ifdef __cplusplus
}
#endif
