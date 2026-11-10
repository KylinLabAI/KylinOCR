// kylin_cls.h — direction classification C API (cross-platform).
//
// PaddleOCR cls model (via PaddleDetect): classifies whether text is
// upright (0°) or upside-down (180°). Used by ALL platforms (iOS/macOS/
// Android/Windows/HarmonyOS NEXT) for consistent rotation detection
// before OCR.
//
// The shared C++ implementation (kylin_cls.cpp) uses ONNX Runtime.
// Each platform links this library and calls the C API via its native
// interop (JNI / C interop / P-Invoke / NAPI).
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/// Opaque handle to a cls engine instance.
typedef struct KylinCls KylinCls;

/// Create a cls engine.
/// @param model_path Path to the ONNX cls model file (e.g. ch_ppocr_mobile_v2.0_cls.onnx).
/// @return Engine handle, or NULL on failure.
KylinCls* kylin_cls_create(const char* model_path);

/// Classify text direction in an image.
/// @param handle Engine handle from kylin_cls_create().
/// @param rgb_data RGB pixel data in HWC layout, uint8.
/// @param width Image width in pixels.
/// @param height Image height in pixels.
/// @return 0 = upright (0°), 1 = upside-down (180°), -1 = error.
int kylin_cls_classify(KylinCls* handle,
                         const uint8_t* rgb_data,
                         int width, int height);

/// Destroy a cls engine and free resources.
/// @param handle Engine handle (may be NULL — safe no-op).
void kylin_cls_destroy(KylinCls* handle);

/// Returns the last error message for this module (thread-local).
/// @return UTF-8, NUL-terminated message, or "" if no error since last reset.
const char* kylin_cls_last_error_message(void);

/// Returns the frozen ABI major version of this library (currently 1).
/// Callers may assert it at load time to detect a wrong-version core. The
/// value is single-sourced from KYLIN_ABI_VERSION_MAJOR in
/// kylin/common/kylin_abi.h, which also carries the full contract
/// (versioning, threading, NULL-handle and string rules).
int kylin_cls_abi_version(void);

/// Clears this module's thread-local last-error buffer, so a caller can
/// bracket a call and test whether it failed on this thread. Contract:
/// kylin/common/kylin_abi.h.
void kylin_cls_reset_last_error(void);

#ifdef __cplusplus
}
#endif
