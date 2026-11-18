// NAPI bridge for the core generic OCR facade (TODO-021). Thin delegation only.
#include <napi/native_api.h>
#include <cstdint>
#include <string>
#include <vector>
#include "kylin_ocr_facade.h"

namespace {

std::string arg_string(napi_env env, napi_value value) {
    size_t length = 0;
    napi_get_value_string_utf8(env, value, nullptr, 0, &length);
    std::string result(length, '\0');
    napi_get_value_string_utf8(env, value, result.data(), result.size() + 1, nullptr);
    return result;
}

napi_value string_value(napi_env env, const char* value) {
    napi_value result = nullptr;
    napi_create_string_utf8(env, value ? value : "", NAPI_AUTO_LENGTH, &result);
    return result;
}

napi_value facade_catalog(napi_env env, napi_callback_info info) {
    size_t argc = 0;
    napi_get_cb_info(env, info, &argc, nullptr, nullptr, nullptr);
    const int count = kylin_ocr_catalog_count();
    napi_value result = nullptr;
    napi_create_array_with_length(env, count, &result);
    for (int index = 0; index < count; ++index) {
        KylinOcrDescriptor descriptor{};
        if (kylin_ocr_catalog_describe(index, &descriptor) == KYLIN_OCR_OK) {
            std::string row = std::string(descriptor.id) + '\x1f' + descriptor.type + '\x1f' +
                              (descriptor.available ? "1" : "0") + '\x1f' + descriptor.skip_reason;
            napi_set_element(env, result, index, string_value(env, row.c_str()));
        }
    }
    return result;
}

napi_value facade_create(napi_env env, napi_callback_info info) {
    size_t argc = 2;
    napi_value args[2] = {nullptr, nullptr};
    napi_get_cb_info(env, info, &argc, args, nullptr, nullptr);
    if (argc < 2) return nullptr;
    const std::string type = arg_string(env, args[0]);
    const std::string id = arg_string(env, args[1]);
    KylinOcrPolicy policy{};
    policy.struct_size = sizeof(policy);
    KylinOcrEngine* engine = nullptr;
    if (kylin_ocr_engine_create(type.c_str(), id.c_str(), &policy, &engine) != KYLIN_OCR_OK) {
        return nullptr;
    }
    napi_value result = nullptr;
    napi_create_bigint_uint64(env, reinterpret_cast<uint64_t>(engine), &result);
    return result;
}

napi_value facade_recognize(napi_env env, napi_callback_info info) {
    size_t argc = 5;
    napi_value args[5] = {nullptr, nullptr, nullptr, nullptr, nullptr};
    napi_get_cb_info(env, info, &argc, args, nullptr, nullptr);
    if (argc < 5) return nullptr;
    uint64_t raw = 0;
    bool lossless = true;
    napi_get_value_bigint_uint64(env, args[0], &raw, &lossless);
    void* data = nullptr;
    size_t length = 0;
    napi_get_typedarray_info(env, args[1], nullptr, &length, &data, nullptr, nullptr);
    int width = 0;
    int height = 0;
    int max_blocks = 0;
    napi_get_value_int32(env, args[2], &width);
    napi_get_value_int32(env, args[3], &height);
    napi_get_value_int32(env, args[4], &max_blocks);
    std::vector<KylinOcrBlock> blocks(static_cast<size_t>(max_blocks));
    int count = 0;
    const int rc = kylin_ocr_engine_recognize(
        reinterpret_cast<KylinOcrEngine*>(raw), static_cast<const uint8_t*>(data),
        width, height, nullptr, blocks.data(), max_blocks, &count, nullptr);
    napi_value result = nullptr;
    napi_create_array_with_length(env, rc == KYLIN_OCR_OK ? count : 0, &result);
    for (int index = 0; index < count && rc == KYLIN_OCR_OK; ++index) {
        std::string text(blocks[static_cast<size_t>(index)].text,
                         static_cast<size_t>(blocks[static_cast<size_t>(index)].text_len));
        napi_set_element(env, result, index, string_value(env, text.c_str()));
    }
    return result;
}

napi_value facade_destroy(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    napi_get_cb_info(env, info, &argc, args, nullptr, nullptr);
    if (argc == 1) {
        uint64_t raw = 0;
        bool lossless = true;
        napi_get_value_bigint_uint64(env, args[0], &raw, &lossless);
        kylin_ocr_engine_destroy(reinterpret_cast<KylinOcrEngine*>(raw));
    }
    return nullptr;
}

napi_value facade_last_error(napi_env env, napi_callback_info) {
    return string_value(env, kylin_ocr_engine_last_error_message());
}

napi_value init(napi_env env, napi_value exports) {
    napi_property_descriptor descriptors[] = {
        {"facadeCatalog", nullptr, facade_catalog, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"facadeCreate", nullptr, facade_create, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"facadeRecognize", nullptr, facade_recognize, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"facadeDestroy", nullptr, facade_destroy, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"facadeLastError", nullptr, facade_last_error, nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(descriptors) / sizeof(descriptors[0]), descriptors);
    return exports;
}

NAPI_MODULE(NODE_GYP_MODULE_NAME, init)

}  // namespace
