// sancask_cls.h — direction classification C API (cross-platform).
//
// PaddleOCR cls model (via PaddleDetect): classifies whether text is
// upright (0°) or upside-down (180°). Used by ALL platforms (iOS/macOS/
// Android/Windows/HarmonyOS NEXT) for consistent rotation detection
// before OCR.
//
// The shared C++ implementation (sancask_cls.cpp) uses ONNX Runtime.
// Each platform links this library and calls the C API via its native
// interop (JNI / C interop / P-Invoke / NAPI).
#pragma once

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

/// Opaque handle to a cls engine instance.
typedef struct SancaskCls SancaskCls;

/// Create a cls engine.
/// @param model_path Path to the ONNX cls model file (e.g. ch_ppocr_mobile_v2.0_cls.onnx).
/// @return Engine handle, or NULL on failure.
SancaskCls* sancask_cls_create(const char* model_path);

/// Classify text direction in an image.
/// @param handle Engine handle from sancask_cls_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @return 0 = upright (0°), 1 = upside-down (180°), -1 = error.
int sancask_cls_classify(SancaskCls* handle,
                         const uint8_t* rgb_data,
                         int width, int height);

/// Destroy a cls engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void sancask_cls_destroy(SancaskCls* handle);

#ifdef __cplusplus
}
#endif
