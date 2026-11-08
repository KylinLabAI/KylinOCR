// kylin_det_napi.cpp — NAPI bridge for HarmonyOS NEXT.
//
// Wraps the cross-platform det C API (kylin_det) so ArkTS can call it via:
//   import nativeDet from 'libdet_napi.so'
//
// Input accepts a raw RGB HWC uint8 buffer (ArrayBuffer / Uint8Array) or an
// OHOS PixelMap. All heavy lifting (preprocess / ONNX inference / DB
// postprocessing) lives in the C++ core; this file only marshals.
//
// Exports:
//   create(modelPath: string): number
//   detect(handle, image, width, height, maxBoxes): Array<{x, y, score}>
//   destroy(handle: number): void
//   lastError(): string
#include "napi/native_api.h"

#include "kylin_det.h"
#include "kylin_napi_common.h"

#include <cstdlib>
#include <cstring>
#include <vector>

// -------------------------------------------------------------------
//  create(modelPath: string): number
// -------------------------------------------------------------------
static napi_value Create(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 1) {
        napi_throw_type_error(env, nullptr, "modelPath (string) required");
        return kylin_napi::MakeInt64(env, 0);
    }
    std::string model_path = kylin_napi::StringFromValue(env, args[0]);
    if (model_path.empty()) {
        napi_throw_type_error(env, nullptr, "modelPath must be non-empty");
        return kylin_napi::MakeInt64(env, 0);
    }
    KylinDet* handle = kylin_det_create(model_path.c_str());
    return kylin_napi::MakeInt64(env, reinterpret_cast<int64_t>(handle));
}

// -------------------------------------------------------------------
//  detect(handle, image, width, height, maxBoxes): Array<box>
// -------------------------------------------------------------------
static napi_value Detect(napi_env env, napi_callback_info info) {
    size_t argc = 5;
    napi_value args[5] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 5) {
        napi_throw_type_error(env, nullptr,
                             "(handle, image, width, height, maxBoxes) required");
        napi_value empty = nullptr;
        napi_create_array_with_length(env, 0, &empty);
        return empty;
    }

    KylinDet* handle =
        static_cast<KylinDet*>(kylin_napi::HandleFromValue(env, args[0]));
    if (!handle) {
        napi_throw_type_error(env, nullptr, "invalid det handle");
        return kylin_napi::MakeEmptyArray(env);
    }

    int32_t width = 0;
    int32_t height = 0;
    int32_t max_boxes = 0;
    napi_get_value_int32(env, args[2], &width);
    napi_get_value_int32(env, args[3], &height);
    napi_get_value_int32(env, args[4], &max_boxes);

    kylin_napi::RgbImage image;
    if (!kylin_napi::ReadRgbImage(env, args[1], width, height, &image)) {
        napi_throw_type_error(env, nullptr,
                             "image must be an RGB buffer or a PixelMap");
        return kylin_napi::MakeEmptyArray(env);
    }
    if (max_boxes <= 0) {
        max_boxes = 1;
    }
    if (max_boxes > 1024) {
        max_boxes = 1024;
    }

    std::vector<KylinTextBox> boxes(static_cast<size_t>(max_boxes));
    int count = 0;
    if (kylin_det_detect(handle, image.rgb.data(), image.width, image.height,
                         boxes.data(), max_boxes, &count) != 0) {
        return kylin_napi::MakeEmptyArray(env);
    }
    if (count < 0) {
        count = 0;
    }
    if (count > max_boxes) {
        count = max_boxes;
    }

    napi_value result = nullptr;
    napi_create_array_with_length(env, static_cast<size_t>(count), &result);
    for (int i = 0; i < count; ++i) {
        napi_value box = kylin_napi::NewObject(env);
        napi_set_named_property(env, box, "x",
                                kylin_napi::MakeFloatArray(env, boxes[i].x, 4));
        napi_set_named_property(env, box, "y",
                                kylin_napi::MakeFloatArray(env, boxes[i].y, 4));
        napi_set_named_property(env, box, "score",
                                kylin_napi::MakeDouble(env, boxes[i].score));
        napi_set_element(env, result, static_cast<uint32_t>(i), box);
    }
    return result;
}

// -------------------------------------------------------------------
//  destroy(handle: number): void
// -------------------------------------------------------------------
static napi_value Destroy(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) == napi_ok &&
        argc >= 1) {
        KylinDet* handle =
            static_cast<KylinDet*>(kylin_napi::HandleFromValue(env, args[0]));
        if (handle) {
            kylin_det_destroy(handle);
        }
    }
    napi_value undefined = nullptr;
    napi_get_undefined(env, &undefined);
    return undefined;
}

// -------------------------------------------------------------------
//  lastError(): string
// -------------------------------------------------------------------
static napi_value LastError(napi_env env, napi_callback_info) {
    const char* message = kylin_det_last_error_message();
    return kylin_napi::MakeString(
        env, message, message ? std::strlen(message) : 0);
}

// -------------------------------------------------------------------
//  Module registration
// -------------------------------------------------------------------
EXTERN_C_START
static napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor desc[] = {
        {"create",    nullptr, Create,    nullptr, nullptr, nullptr, napi_default, nullptr},
        {"detect",    nullptr, Detect,    nullptr, nullptr, nullptr, napi_default, nullptr},
        {"destroy",   nullptr, Destroy,   nullptr, nullptr, nullptr, napi_default, nullptr},
        {"lastError", nullptr, LastError, nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(desc) / sizeof(desc[0]), desc);
    return exports;
}
EXTERN_C_END

static napi_module detModule = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = nullptr,
    .nm_register_func = Init,
    .nm_modname = "det_napi",
    .nm_priv = ((void*)0),
    .reserved = {0},
};

extern "C" __attribute__((constructor)) void RegisterDetModule(void) {
    napi_module_register(&detModule);
}
