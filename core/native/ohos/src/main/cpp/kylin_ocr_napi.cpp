// kylin_ocr_napi.cpp — NAPI bridge for HarmonyOS NEXT.
//
// Wraps the combined det + rec pipeline C API (kylin_ocr) so ArkTS can call
// it via:
//   import nativeOcr from 'libocr_napi.so'
//
// Input accepts a raw RGB HWC uint8 buffer (ArrayBuffer / Uint8Array) or an
// OHOS PixelMap. Rotation is CORE COMPUTE: `rotate180` calls
// kylin_image_rotate180 and ArkTS never reimplements it.
//
// Exports:
//   create(detModelPath, recModelPath, dictPath): number
//   recognize(handle, image, width, height, maxResults): Array<block>
//   rotate180(image, width, height): Uint8Array
//   destroy(handle: number): void
//   lastError(): string
#include "napi/native_api.h"

#include "kylin_napi_common.h"
#include "kylin_ocr.h"

#include <cstdlib>
#include <cstring>
#include <vector>

// -------------------------------------------------------------------
//  create(detModelPath, recModelPath, dictPath): number
// -------------------------------------------------------------------
static napi_value Create(napi_env env, napi_callback_info info) {
    size_t argc = 3;
    napi_value args[3] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 3) {
        napi_throw_type_error(
            env, nullptr,
            "(detModelPath, recModelPath, dictPath) strings required");
        return kylin_napi::MakeInt64(env, 0);
    }
    std::string det_path = kylin_napi::StringFromValue(env, args[0]);
    std::string rec_path = kylin_napi::StringFromValue(env, args[1]);
    std::string dict_path = kylin_napi::StringFromValue(env, args[2]);
    if (det_path.empty() || rec_path.empty() || dict_path.empty()) {
        napi_throw_type_error(env, nullptr, "model/dict paths must be non-empty");
        return kylin_napi::MakeInt64(env, 0);
    }
    KylinOcr* handle = kylin_ocr_create(
        det_path.c_str(), rec_path.c_str(), dict_path.c_str());
    return kylin_napi::MakeInt64(env, reinterpret_cast<int64_t>(handle));
}

// -------------------------------------------------------------------
//  recognize(handle, image, width, height, maxResults): Array<block>
// -------------------------------------------------------------------
static napi_value Recognize(napi_env env, napi_callback_info info) {
    size_t argc = 5;
    napi_value args[5] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 5) {
        napi_throw_type_error(
            env, nullptr,
            "(handle, image, width, height, maxResults) required");
        return kylin_napi::MakeEmptyArray(env);
    }

    KylinOcr* handle =
        static_cast<KylinOcr*>(kylin_napi::HandleFromValue(env, args[0]));
    if (!handle) {
        napi_throw_type_error(env, nullptr, "invalid ocr handle");
        return kylin_napi::MakeEmptyArray(env);
    }

    int32_t width = 0;
    int32_t height = 0;
    int32_t max_results = 0;
    napi_get_value_int32(env, args[2], &width);
    napi_get_value_int32(env, args[3], &height);
    napi_get_value_int32(env, args[4], &max_results);

    kylin_napi::RgbImage image;
    if (!kylin_napi::ReadRgbImage(env, args[1], width, height, &image)) {
        napi_throw_type_error(env, nullptr,
                             "image must be an RGB buffer or a PixelMap");
        return kylin_napi::MakeEmptyArray(env);
    }
    if (max_results <= 0) {
        max_results = 1;
    }
    if (max_results > 1024) {
        max_results = 1024;
    }

    std::vector<KylinOcrResult> results(static_cast<size_t>(max_results));
    int count = 0;
    if (kylin_ocr_recognize(handle, image.rgb.data(), image.width, image.height,
                            results.data(), max_results, &count) != 0) {
        return kylin_napi::MakeEmptyArray(env);
    }
    if (count < 0) {
        count = 0;
    }
    if (count > max_results) {
        count = max_results;
    }

    napi_value array = nullptr;
    napi_create_array_with_length(env, static_cast<size_t>(count), &array);
    for (int i = 0; i < count; ++i) {
        const KylinOcrResult& result = results[i];
        // text_len is the authoritative UTF-8 byte length (kylin_ocr.h).
        int text_len = result.text_len;
        if (text_len < 0) {
            text_len = 0;
        }
        if (text_len > static_cast<int>(sizeof(result.text))) {
            text_len = static_cast<int>(sizeof(result.text));
        }
        if (text_len == 0 && result.text[0] != '\0') {
            text_len = static_cast<int>(std::strlen(result.text));
        }

        napi_value block = kylin_napi::NewObject(env);
        napi_set_named_property(
            env, block, "box",
            kylin_napi::MakeFloatArray(env, result.box, 8));
        napi_set_named_property(
            env, block, "text",
            kylin_napi::MakeString(env, result.text,
                                   static_cast<size_t>(text_len)));
        napi_set_named_property(
            env, block, "confidence",
            kylin_napi::MakeDouble(env, static_cast<double>(result.confidence)));
        napi_set_element(env, array, static_cast<uint32_t>(i), block);
    }
    return array;
}

// -------------------------------------------------------------------
//  rotate180(image, width, height): Uint8Array
//    Core compute only: delegates to kylin_image_rotate180.
// -------------------------------------------------------------------
static napi_value Rotate180(napi_env env, napi_callback_info info) {
    size_t argc = 3;
    napi_value args[3] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 3) {
        napi_throw_type_error(env, nullptr,
                             "(image, width, height) required");
        return kylin_napi::MakeEmptyUint8Array(env);
    }

    int32_t width = 0;
    int32_t height = 0;
    napi_get_value_int32(env, args[1], &width);
    napi_get_value_int32(env, args[2], &height);

    kylin_napi::RgbImage source;
    if (!kylin_napi::ReadRgbImage(env, args[0], width, height, &source)) {
        napi_throw_type_error(env, nullptr,
                             "image must be an RGB buffer or a PixelMap");
        return kylin_napi::MakeEmptyUint8Array(env);
    }

    std::vector<uint8_t> rotated(source.rgb.size());
    kylin_image_rotate180(source.rgb.data(), source.width, source.height,
                          rotated.data());
    return kylin_napi::MakeUint8Array(env, rotated);
}

// -------------------------------------------------------------------
//  destroy(handle: number): void
// -------------------------------------------------------------------
static napi_value Destroy(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) == napi_ok &&
        argc >= 1) {
        KylinOcr* handle =
            static_cast<KylinOcr*>(kylin_napi::HandleFromValue(env, args[0]));
        if (handle) {
            kylin_ocr_destroy(handle);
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
    const char* message = kylin_ocr_last_error_message();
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
        {"recognize", nullptr, Recognize, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"rotate180", nullptr, Rotate180, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"destroy",   nullptr, Destroy,   nullptr, nullptr, nullptr, napi_default, nullptr},
        {"lastError", nullptr, LastError, nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(desc) / sizeof(desc[0]), desc);
    return exports;
}
EXTERN_C_END

static napi_module ocrModule = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = nullptr,
    .nm_register_func = Init,
    .nm_modname = "ocr_napi",
    .nm_priv = ((void*)0),
    .reserved = {0},
};

extern "C" __attribute__((constructor)) void RegisterOcrModule(void) {
    napi_module_register(&ocrModule);
}
