// kylin_napi_common.h — shared NAPI marshalling helpers for the HarmonyOS
// NEXT bridges (cls / det / rec / ocr).
//
// Keeps the four bridges on one pixel-input contract:
//   * a raw RGB HWC uint8 buffer (ArrayBuffer or Uint8Array), or
//   * an OHOS PixelMap (RGBA_8888), converted via OH_PixelmapNative_*.
// Everything else (preprocess / inference / postprocess) stays in the C++ core.
#pragma once

#include "napi/native_api.h"
#include <multimedia/image_framework/image/pixelmap_native.h>

#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace kylin_napi {

/// RGB HWC uint8 image extracted from a JS value.
struct RgbImage {
    std::vector<uint8_t> rgb;
    int32_t width = 0;
    int32_t height = 0;
};

/// Reinterpret an int64 (passed from ArkTS as number) as an engine handle.
inline void* HandleFromValue(napi_env env, napi_value value) {
    int64_t handle_int = 0;
    if (napi_get_value_int64(env, value, &handle_int) != napi_ok) {
        return nullptr;
    }
    return reinterpret_cast<void*>(handle_int);
}

/// Read a JS string into a UTF-8 std::string. Returns empty on failure.
inline std::string StringFromValue(napi_env env, napi_value value) {
    size_t len = 0;
    if (napi_get_value_string_utf8(env, value, nullptr, 0, &len) != napi_ok) {
        return std::string();
    }
    // napi_get_value_string_utf8 writes at most `bufsize` bytes INCLUDING the
    // terminator, so the buffer must hold len + 1 bytes.
    std::vector<char> buffer(len + 1, '\0');
    size_t written = 0;
    if (napi_get_value_string_utf8(env, value, buffer.data(), buffer.size(),
                                   &written) != napi_ok) {
        return std::string();
    }
    return std::string(buffer.data(), written);
}

inline napi_value MakeInt32(napi_env env, int32_t value) {
    napi_value result = nullptr;
    napi_create_int32(env, value, &result);
    return result;
}

inline napi_value MakeInt64(napi_env env, int64_t value) {
    napi_value result = nullptr;
    napi_create_int64(env, value, &result);
    return result;
}

inline napi_value MakeDouble(napi_env env, double value) {
    napi_value result = nullptr;
    napi_create_double(env, value, &result);
    return result;
}

inline napi_value MakeString(napi_env env, const char* data, size_t length) {
    napi_value result = nullptr;
    napi_create_string_utf8(env, data ? data : "", length, &result);
    return result;
}

inline napi_value NewObject(napi_env env) {
    napi_value result = nullptr;
    napi_create_object(env, &result);
    return result;
}

inline napi_value MakeFloatArray(napi_env env, const float* values, int count) {
    napi_value array = nullptr;
    napi_create_array_with_length(env, static_cast<size_t>(count), &array);
    for (int i = 0; i < count; ++i) {
        napi_value number = MakeDouble(env, static_cast<double>(values[i]));
        napi_set_element(env, array, static_cast<uint32_t>(i), number);
    }
    return array;
}

inline napi_value MakeEmptyArray(napi_env env) {
    napi_value array = nullptr;
    napi_create_array_with_length(env, 0, &array);
    return array;
}

inline napi_value MakeEmptyUint8Array(napi_env env) {
    napi_value array_buffer = nullptr;
    void* data = nullptr;
    napi_create_arraybuffer(env, 0, &data, &array_buffer);
    napi_value typed_array = nullptr;
    napi_create_typedarray(env, napi_uint8_array, 0, array_buffer, 0, &typed_array);
    return typed_array;
}

/// Copy an RGB byte vector into a JS Uint8Array (fresh ArrayBuffer).
inline napi_value MakeUint8Array(napi_env env, const std::vector<uint8_t>& bytes) {
    napi_value array_buffer = nullptr;
    void* data = nullptr;
    if (napi_create_arraybuffer(env, bytes.size(), &data, &array_buffer) != napi_ok) {
        return MakeEmptyUint8Array(env);
    }
    if (!bytes.empty()) {
        std::memcpy(data, bytes.data(), bytes.size());
    }
    napi_value typed_array = nullptr;
    napi_create_typedarray(env, napi_uint8_array, bytes.size(), array_buffer, 0,
                           &typed_array);
    return typed_array;
}

/// Extract a raw uint8 view from an ArrayBuffer or Uint8Array.
inline bool ReadRawBuffer(napi_env env, napi_value value, const uint8_t** data,
                          size_t* size) {
    bool is_array_buffer = false;
    if (napi_is_arraybuffer(env, value, &is_array_buffer) == napi_ok &&
        is_array_buffer) {
        void* buffer_data = nullptr;
        size_t buffer_size = 0;
        if (napi_get_arraybuffer_info(env, value, &buffer_data, &buffer_size) !=
            napi_ok) {
            return false;
        }
        *data = static_cast<const uint8_t*>(buffer_data);
        *size = buffer_size;
        return true;
    }

    bool is_typed_array = false;
    if (napi_is_typedarray(env, value, &is_typed_array) == napi_ok &&
        is_typed_array) {
        napi_typedarray_type type;
        size_t length = 0;
        void* typed_data = nullptr;
        napi_value array_buffer = nullptr;
        size_t byte_offset = 0;
        if (napi_get_typedarray_info(env, value, &type, &length, &typed_data,
                                     &array_buffer, &byte_offset) != napi_ok) {
            return false;
        }
        if (type != napi_uint8_array && type != napi_uint8_clamped_array) {
            return false;
        }
        *data = static_cast<const uint8_t*>(typed_data);
        *size = length;
        return true;
    }
    return false;
}

/// Read an RGBA_8888 PixelMap into an RGB HWC uint8 buffer.
///
/// The Image Kit NDK names are the API-12+ `OH_PixelmapNative_*` spelling
/// (`OH_PixelMapNative_*` no longer exists in the shipped sysroot), and image
/// info is a separately allocated `OH_Pixelmap_ImageInfo` read through getters
/// instead of the removed `OhosPixelMapInfo` struct.
inline bool ReadPixelMap(napi_env env, napi_value value, RgbImage* out) {
    OH_PixelmapNative* pixelmap = nullptr;
    if (OH_PixelmapNative_ConvertPixelmapNativeFromNapi(env, value, &pixelmap) !=
            IMAGE_SUCCESS ||
        pixelmap == nullptr) {
        // Not a PixelMap: drop the exception the conversion may have raised so
        // the caller can report its own argument error.
        napi_value ignored = nullptr;
        napi_get_and_clear_last_exception(env, &ignored);
        return false;
    }

    OH_Pixelmap_ImageInfo* info = nullptr;
    if (OH_PixelmapImageInfo_Create(&info) != IMAGE_SUCCESS || info == nullptr) {
        OH_PixelmapNative_Release(pixelmap);
        return false;
    }
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t row_size = 0;
    int32_t pixel_format = 0;
    const bool described =
        OH_PixelmapNative_GetImageInfo(pixelmap, info) == IMAGE_SUCCESS &&
        OH_PixelmapImageInfo_GetWidth(info, &width) == IMAGE_SUCCESS &&
        OH_PixelmapImageInfo_GetHeight(info, &height) == IMAGE_SUCCESS &&
        OH_PixelmapImageInfo_GetRowStride(info, &row_size) == IMAGE_SUCCESS &&
        OH_PixelmapImageInfo_GetPixelFormat(info, &pixel_format) == IMAGE_SUCCESS;
    // The info object is its own allocation: release it before any early return
    // so a rejected image cannot leak it.
    OH_PixelmapImageInfo_Release(info);
    if (!described || width == 0 || height == 0) {
        OH_PixelmapNative_Release(pixelmap);
        return false;
    }

    // Only RGBA_8888 has the byte layout the extraction loop below assumes;
    // any other format would silently swap channels or read past the row.
    if (pixel_format != PIXEL_FORMAT_RGBA_8888) {
        OH_PixelmapNative_Release(pixelmap);
        napi_throw_type_error(env, nullptr,
                              "PixelMap must be RGBA_8888");
        return false;
    }
    // A row must hold at least width * 4 bytes; a smaller stride means the
    // pixel data is not the RGBA_8888 layout the loop is about to walk.
    if (static_cast<size_t>(row_size) < static_cast<size_t>(width) * 4) {
        OH_PixelmapNative_Release(pixelmap);
        napi_throw_type_error(env, nullptr,
                              "PixelMap rowSize is smaller than width * 4");
        return false;
    }

    void* pixels = nullptr;
    if (OH_PixelmapNative_AccessPixels(pixelmap, &pixels) != IMAGE_SUCCESS ||
        pixels == nullptr) {
        OH_PixelmapNative_Release(pixelmap);
        return false;
    }

    const int width_px = static_cast<int>(width);
    const int height_px = static_cast<int>(height);
    std::vector<uint8_t> rgb(static_cast<size_t>(width_px) * height_px * 3);
    const uint8_t* src = static_cast<const uint8_t*>(pixels);
    const int32_t row_bytes = static_cast<int32_t>(row_size);
    for (int y = 0; y < height_px; ++y) {
        const uint8_t* row = src + static_cast<size_t>(y) * row_bytes;
        for (int x = 0; x < width_px; ++x) {
            const uint8_t* px = row + static_cast<size_t>(x) * 4;  // RGBA
            uint8_t* dst =
                &rgb[(static_cast<size_t>(y) * width_px + x) * 3];
            dst[0] = px[0];  // R
            dst[1] = px[1];  // G
            dst[2] = px[2];  // B
        }
    }

    OH_PixelmapNative_UnaccessPixels(pixelmap);
    OH_PixelmapNative_Release(pixelmap);

    out->width = width_px;
    out->height = height_px;
    out->rgb.swap(rgb);
    return true;
}

/// Read a JS image argument: raw RGB HWC buffer first, PixelMap as fallback.
/// `width` / `height` are required for raw buffers and ignored for PixelMaps.
inline bool ReadRgbImage(napi_env env, napi_value value, int32_t width,
                         int32_t height, RgbImage* out) {
    const uint8_t* raw = nullptr;
    size_t raw_size = 0;
    if (ReadRawBuffer(env, value, &raw, &raw_size)) {
        if (width <= 0 || height <= 0) {
            return false;
        }
        const size_t expected = static_cast<size_t>(width) * height * 3;
        if (raw_size < expected) {
            return false;
        }
        out->width = width;
        out->height = height;
        out->rgb.assign(raw, raw + expected);
        return true;
    }
    return ReadPixelMap(env, value, out);
}

}  // namespace kylin_napi
