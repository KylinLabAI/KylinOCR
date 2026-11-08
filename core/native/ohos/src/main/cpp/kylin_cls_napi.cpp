// kylin_cls_napi.cpp — NAPI bridge for HarmonyOS NEXT.
//
// Wraps the cross-platform cls C API (kylin_cls) so ArkTS
// (KylinOcrCore.ets) can call it via:
//   import nativeCls from 'libcls_napi.so'
//
// Converts an OHOS PixelMap (RGBA_8888) to an RGB HWC uint8 buffer and passes
// it to kylin_cls_classify. All heavy lifting (preprocess / ONNX inference /
// argmax) lives in the C++ core; this file only does pixel extraction and NAPI
// marshalling.
//
// Exports:
//   createCls(modelPath: string): number
//   clsClassify(handle: number, image, width?, height?): number
//   destroyCls(handle: number): void
//   lastError(): string
#include "napi/native_api.h"
#include <multimedia/image_framework/image/pixelmap_native.h>

#include "kylin_cls.h"
#include "kylin_napi_common.h"

#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {

// Reinterpret an int64 (passed from ArkTS as number) as a cls engine handle.
KylinCls* HandleFromValue(napi_env env, napi_value value) {
    int64_t handle_int = 0;
    if (napi_get_value_int64(env, value, &handle_int) != napi_ok) {
        return nullptr;
    }
    return reinterpret_cast<KylinCls*>(handle_int);
}

napi_value MakeInt32(napi_env env, int32_t v) {
    napi_value result = nullptr;
    napi_create_int32(env, v, &result);
    return result;
}

napi_value MakeInt64(napi_env env, int64_t v) {
    napi_value result = nullptr;
    napi_create_int64(env, v, &result);
    return result;
}

}  // namespace

// -------------------------------------------------------------------
//  createCls(modelPath: string): number
//    Returns the engine handle as an int64 (pointer). 0 on failure.
// -------------------------------------------------------------------
static napi_value CreateCls(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc < 1) {
        napi_throw_type_error(env, nullptr, "modelPath (string) required");
        return MakeInt64(env, 0);
    }
    std::string model_path = kylin_napi::StringFromValue(env, args[0]);
    if (model_path.empty()) {
        napi_throw_type_error(env, nullptr, "modelPath must be non-empty");
        return MakeInt64(env, 0);
    }
    KylinCls* handle = kylin_cls_create(model_path.c_str());
    return MakeInt64(env, reinterpret_cast<int64_t>(handle));
}

// -------------------------------------------------------------------
//  clsClassify(handle: number, image, width?, height?): number
//    `image` is a PixelMap, or a raw RGB HWC buffer with width/height.
//    Returns 0 = upright, 1 = 180°, -1 = error.
// -------------------------------------------------------------------
static napi_value ClsClassify(napi_env env, napi_callback_info info) {
    size_t argc = 4;
    napi_value args[4] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc < 2) {
        napi_throw_type_error(env, nullptr, "(handle, pixelMap) required");
        return MakeInt32(env, -1);
    }

    KylinCls* handle = HandleFromValue(env, args[0]);
    if (!handle) {
        return MakeInt32(env, -1);
    }

    int32_t width = 0;
    int32_t height = 0;
    if (argc >= 4) {
        napi_get_value_int32(env, args[2], &width);
        napi_get_value_int32(env, args[3], &height);
    }

    kylin_napi::RgbImage image;
    if (!kylin_napi::ReadRgbImage(env, args[1], width, height, &image)) {
        return MakeInt32(env, -1);
    }

    int cls_result = kylin_cls_classify(handle, image.rgb.data(), image.width, image.height);
    return MakeInt32(env, cls_result);
}

// -------------------------------------------------------------------
//  destroyCls(handle: number): void
// -------------------------------------------------------------------
static napi_value DestroyCls(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) == napi_ok && argc >= 1) {
        KylinCls* handle = HandleFromValue(env, args[0]);
        if (handle) {
            kylin_cls_destroy(handle);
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
    const char* message = kylin_cls_last_error_message();
    return kylin_napi::MakeString(
        env, message, message ? std::strlen(message) : 0);
}

// -------------------------------------------------------------------
//  Module registration
// -------------------------------------------------------------------
EXTERN_C_START
static napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor desc[] = {
        {"createCls",   nullptr, CreateCls,   nullptr, nullptr, nullptr, napi_default, nullptr},
        {"clsClassify", nullptr, ClsClassify, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"destroyCls",  nullptr, DestroyCls,  nullptr, nullptr, nullptr, napi_default, nullptr},
        {"lastError",   nullptr, LastError,   nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(desc) / sizeof(desc[0]), desc);
    return exports;
}
EXTERN_C_END

static napi_module clsModule = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = nullptr,
    .nm_register_func = Init,
    .nm_modname = "cls_napi",
    .nm_priv = ((void*)0),
    .reserved = {0},
};

extern "C" __attribute__((constructor)) void RegisterClsModule(void) {
    napi_module_register(&clsModule);
}
