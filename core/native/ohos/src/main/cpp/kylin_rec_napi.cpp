// kylin_rec_napi.cpp — NAPI bridge for HarmonyOS NEXT.
//
// Wraps the cross-platform rec C API (kylin_rec) so ArkTS can call it via:
//   import nativeRec from 'librec_napi.so'
//
// Input accepts a raw RGB HWC uint8 buffer (ArrayBuffer / Uint8Array) or an
// OHOS PixelMap. All heavy lifting (resize / ONNX inference / CTC decode)
// lives in the C++ core.
//
// Exports:
//   create(modelPath: string, dictPath: string): number
//   recognize(handle, image, width, height, maxTextBytes?): {text, confidence}
//   destroy(handle: number): void
//   lastError(): string
#include "napi/native_api.h"

#include "kylin_napi_common.h"
#include "kylin_rec.h"

#include <cstdlib>
#include <cstring>
#include <vector>

static constexpr int REC_DEFAULT_TEXT_BYTES = 1024;

// -------------------------------------------------------------------
//  create(modelPath: string, dictPath: string): number
// -------------------------------------------------------------------
static napi_value Create(napi_env env, napi_callback_info info) {
    size_t argc = 2;
    napi_value args[2] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 2) {
        napi_throw_type_error(env, nullptr,
                             "(modelPath, dictPath) strings required");
        return kylin_napi::MakeInt64(env, 0);
    }
    std::string model_path = kylin_napi::StringFromValue(env, args[0]);
    std::string dict_path = kylin_napi::StringFromValue(env, args[1]);
    if (model_path.empty() || dict_path.empty()) {
        napi_throw_type_error(env, nullptr,
                             "modelPath and dictPath must be non-empty");
        return kylin_napi::MakeInt64(env, 0);
    }
    KylinRec* handle =
        kylin_rec_create(model_path.c_str(), dict_path.c_str());
    return kylin_napi::MakeInt64(env, reinterpret_cast<int64_t>(handle));
}

// -------------------------------------------------------------------
//  recognize(handle, image, width, height, maxTextBytes?): result
// -------------------------------------------------------------------
static napi_value Recognize(napi_env env, napi_callback_info info) {
    size_t argc = 5;
    napi_value args[5] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok ||
        argc < 4) {
        napi_throw_type_error(
            env, nullptr,
            "(handle, image, width, height, maxTextBytes?) required");
        napi_value empty = kylin_napi::NewObject(env);
        napi_set_named_property(env, empty, "text",
                                kylin_napi::MakeString(env, "", 0));
        napi_set_named_property(env, empty, "confidence",
                                kylin_napi::MakeDouble(env, 0.0));
        return empty;
    }

    KylinRec* handle =
        static_cast<KylinRec*>(kylin_napi::HandleFromValue(env, args[0]));
    if (!handle) {
        napi_throw_type_error(env, nullptr, "invalid rec handle");
    }

    int32_t width = 0;
    int32_t height = 0;
    napi_get_value_int32(env, args[2], &width);
    napi_get_value_int32(env, args[3], &height);

    int32_t max_text_bytes = REC_DEFAULT_TEXT_BYTES;
    if (argc >= 5) {
        napi_get_value_int32(env, args[4], &max_text_bytes);
    }
    if (max_text_bytes <= 0) {
        max_text_bytes = 1;
    }
    if (max_text_bytes > 65536) {
        max_text_bytes = 65536;
    }

    kylin_napi::RgbImage image;
    if (!handle || !kylin_napi::ReadRgbImage(env, args[1], width, height,
                                             &image)) {
        napi_value failed = kylin_napi::NewObject(env);
        napi_set_named_property(env, failed, "text",
                                kylin_napi::MakeString(env, "", 0));
        napi_set_named_property(env, failed, "confidence",
                                kylin_napi::MakeDouble(env, 0.0));
        return failed;
    }

    std::vector<char> text(static_cast<size_t>(max_text_bytes), '\0');
    float confidence = 0.0f;
    const int status = kylin_rec_recognize(
        handle, image.rgb.data(), image.width, image.height, text.data(),
        max_text_bytes, &confidence);

    size_t text_len = 0;
    if (status == 0) {
        while (text_len < text.size() && text[text_len] != '\0') {
            ++text_len;
        }
    }

    napi_value result = kylin_napi::NewObject(env);
    napi_set_named_property(
        env, result, "text",
        kylin_napi::MakeString(env, text.data(), text_len));
    napi_set_named_property(
        env, result, "confidence",
        kylin_napi::MakeDouble(env, static_cast<double>(confidence)));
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
        KylinRec* handle =
            static_cast<KylinRec*>(kylin_napi::HandleFromValue(env, args[0]));
        if (handle) {
            kylin_rec_destroy(handle);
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
    const char* message = kylin_rec_last_error_message();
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
        {"destroy",   nullptr, Destroy,   nullptr, nullptr, nullptr, napi_default, nullptr},
        {"lastError", nullptr, LastError, nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(desc) / sizeof(desc[0]), desc);
    return exports;
}
EXTERN_C_END

static napi_module recModule = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = nullptr,
    .nm_register_func = Init,
    .nm_modname = "rec_napi",
    .nm_priv = ((void*)0),
    .reserved = {0},
};

extern "C" __attribute__((constructor)) void RegisterRecModule(void) {
    napi_module_register(&recModule);
}
