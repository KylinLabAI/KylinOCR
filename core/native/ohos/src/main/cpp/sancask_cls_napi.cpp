// sancask_cls_napi.cpp — NAPI bridge for HarmonyOS NEXT.
//
// Wraps the cross-platform cls C API (sancask_cls) so ArkTS
// (SanCaskOcrCore.ets) can call it via:
//   import nativeCls from 'libcls_napi.so'
//
// Converts an OHOS PixelMap (RGBA_8888) to an RGB HWC uint8 buffer and passes
// it to sancask_cls_classify. All heavy lifting (preprocess / ONNX inference /
// argmax) lives in the C++ core; this file only does pixel extraction and NAPI
// marshalling.
//
// Exports:
//   createCls(modelPath: string): number
//   clsClassify(handle: number, pixelMap: image.PixelMap): number
//   destroyCls(handle: number): void
#include "napi/native_api.h"
#include <multimedia/image_framework/image/pixelmap_native.h>

#include "sancask_cls.h"

#include <cstdint>
#include <cstdlib>
#include <string>
#include <vector>

namespace {

// Reinterpret an int64 (passed from ArkTS as number) as a cls engine handle.
SancaskCls* HandleFromValue(napi_env env, napi_value value) {
    int64_t handle_int = 0;
    if (napi_get_value_int64(env, value, &handle_int) != napi_ok) {
        return nullptr;
    }
    return reinterpret_cast<SancaskCls*>(handle_int);
}

// Read a JS string into a UTF-8 std::string. Returns empty on failure.
std::string StringFromValue(napi_env env, napi_value value) {
    size_t len = 0;
    if (napi_get_value_string_utf8(env, value, nullptr, 0, &len) != napi_ok) {
        return std::string();
    }
    std::string out(len, '\0');
    size_t written = 0;
    if (napi_get_value_string_utf8(env, value, &out[0], len + 1, &written) != napi_ok) {
        return std::string();
    }
    out.resize(written);
    return out;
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
    std::string model_path = StringFromValue(env, args[0]);
    if (model_path.empty()) {
        napi_throw_type_error(env, nullptr, "modelPath must be non-empty");
        return MakeInt64(env, 0);
    }
    SancaskCls* handle = sancask_cls_create(model_path.c_str());
    return MakeInt64(env, reinterpret_cast<int64_t>(handle));
}

// -------------------------------------------------------------------
//  clsClassify(handle: number, pixelMap: image.PixelMap): number
//    Returns 0 = upright, 1 = 180°, -1 = error.
// -------------------------------------------------------------------
static napi_value ClsClassify(napi_env env, napi_callback_info info) {
    size_t argc = 2;
    napi_value args[2] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc < 2) {
        napi_throw_type_error(env, nullptr, "(handle, pixelMap) required");
        return MakeInt32(env, -1);
    }

    SancaskCls* handle = HandleFromValue(env, args[0]);
    if (!handle) {
        return MakeInt32(env, -1);
    }

    // Obtain a native PixelMap handle from the JS PixelMap object.
    OH_PixelMapNative* native_pixelmap = nullptr;
    int32_t err = OH_PixelMapNative_CreateNativePixelMap(env, args[1], &native_pixelmap);
    if (err != 0 || native_pixelmap == nullptr) {
        return MakeInt32(env, -1);
    }

    OhosPixelMapInfo pm_info;
    err = OH_PixelMapNative_GetImageInfo(native_pixelmap, &pm_info);
    if (err != 0) {
        OH_PixelMapNative_ReleaseNativePixelMap(native_pixelmap);
        return MakeInt32(env, -1);
    }

    const int width = static_cast<int>(pm_info.width);
    const int height = static_cast<int>(pm_info.height);
    if (width <= 0 || height <= 0) {
        OH_PixelMapNative_ReleaseNativePixelMap(native_pixelmap);
        return MakeInt32(env, -1);
    }

    // Access raw pixel data. HarmonyOS NEXT PixelMaps created via
    // imageSource.createPixelMap() default to RGBA_8888 (4 bytes/pixel).
    void* pixels = nullptr;
    err = OH_PixelMapNative_AccessPixels(native_pixelmap, &pixels);
    if (err != 0 || pixels == nullptr) {
        OH_PixelMapNative_ReleaseNativePixelMap(native_pixelmap);
        return MakeInt32(env, -1);
    }

    // Convert RGBA_8888 → RGB HWC, honoring rowSize (bytes per row, may
    // include stride padding).
    const int pixel_count = width * height;
    std::vector<uint8_t> rgb(static_cast<size_t>(pixel_count) * 3);
    const uint8_t* src = static_cast<const uint8_t*>(pixels);
    const int32_t row_bytes = pm_info.rowSize;
    for (int y = 0; y < height; ++y) {
        const uint8_t* row = src + static_cast<size_t>(y) * row_bytes;
        for (int x = 0; x < width; ++x) {
            const uint8_t* px = row + static_cast<size_t>(x) * 4;  // RGBA
            uint8_t* dst = &rgb[(static_cast<size_t>(y) * width + x) * 3];
            dst[0] = px[0];  // R
            dst[1] = px[1];  // G
            dst[2] = px[2];  // B
        }
    }

    OH_PixelMapNative_UnAccessPixels(native_pixelmap);
    OH_PixelMapNative_ReleaseNativePixelMap(native_pixelmap);

    int cls_result = sancask_cls_classify(handle, rgb.data(), width, height);
    return MakeInt32(env, cls_result);
}

// -------------------------------------------------------------------
//  destroyCls(handle: number): void
// -------------------------------------------------------------------
static napi_value DestroyCls(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) == napi_ok && argc >= 1) {
        SancaskCls* handle = HandleFromValue(env, args[0]);
        if (handle) {
            sancask_cls_destroy(handle);
        }
    }
    napi_value undefined = nullptr;
    napi_get_undefined(env, &undefined);
    return undefined;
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
