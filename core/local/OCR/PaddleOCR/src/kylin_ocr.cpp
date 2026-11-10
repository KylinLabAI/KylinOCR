// kylin_ocr.cpp — combined OCR pipeline (det + rec).
//
// Orchestrates the full PaddleOCR flow:
//   1. Run det → get text boxes
//   2. For each box, crop the text region from the original image
//   3. Run rec on each crop → get text + confidence
//   4. Combine into KylinOcrResult
//
// See kylin_ocr.h for the public C API.
#include "kylin_ocr.h"
#include "kylin_abi.h"
#include "kylin_det.h"
#include "kylin_rec.h"
#include "kylin_image.h"
#include "kylin_geometry.h"
#include "kylin_log.h"

#include <memory>
#include <vector>
#include <string>
#include <cstring>
#include <cmath>
#include <algorithm>
#include <new>

struct KylinOcr {
    KylinDet* det = nullptr;
    KylinRec* rec = nullptr;
};

extern "C" {

// Thread-local last-error buffer (kylin-sdk-architecture.md §2.2: detailed
// error info is retrieved via a separate last_error_message() interface).
static thread_local std::string g_ocr_error;

const char* kylin_ocr_last_error_message(void) {
    return g_ocr_error.c_str();
}

int kylin_ocr_abi_version(void) {
    return KYLIN_ABI_VERSION_MAJOR;
}

void kylin_ocr_reset_last_error(void) {
    g_ocr_error.clear();
}

KylinOcr* kylin_ocr_create(const char* det_model_path,
                                const char* rec_model_path,
                                const char* dict_path) {
    // Initialize unified local-file logger (skills/logger-architect contract).
    kylin::log_init("kylin-ocr-engine");
    kylin::log_info("ocr", "engine create", {
        {"det_model_path", det_model_path ? det_model_path : ""},
        {"rec_model_path", rec_model_path ? rec_model_path : ""},
    });
    if (!det_model_path || !rec_model_path || !dict_path) {
        g_ocr_error = "kylin_ocr_create: null model/ dict path";
        return nullptr;
    }

    auto* engine = new (std::nothrow) KylinOcr();
    if (!engine) {
        g_ocr_error = "kylin_ocr_create: out of memory";
        return nullptr;
    }

    engine->det = kylin_det_create(det_model_path);
    if (!engine->det) {
        // Surface the child engine's diagnosis instead of failing silently:
        // callers only see kylin_ocr_last_error_message().
        g_ocr_error = std::string("kylin_ocr_create: failed to create det engine: ") +
                      kylin_det_last_error_message();
        delete engine;
        return nullptr;
    }

    engine->rec = kylin_rec_create(rec_model_path, dict_path);
    if (!engine->rec) {
        g_ocr_error = std::string("kylin_ocr_create: failed to create rec engine: ") +
                      kylin_rec_last_error_message();
        kylin_det_destroy(engine->det);
        delete engine;
        return nullptr;
    }

    return engine;
}

int kylin_ocr_recognize(KylinOcr* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          KylinOcrResult* out_results, int max_results,
                          int* out_count) {
    if (!handle || !rgb_data || !out_results || !out_count ||
        width <= 0 || height <= 0 || max_results <= 0) {
        g_ocr_error = "kylin_ocr_recognize: invalid arguments";
        if (out_count) *out_count = 0;
        return -1;
    }
    *out_count = 0;

    // Step 1: Detect text boxes
    // Allocate enough space for detected boxes
    const int max_boxes = std::min(max_results, 256);
    std::vector<KylinTextBox> boxes(max_boxes);
    int box_count = 0;

    if (kylin_det_detect(handle->det, rgb_data, width, height,
                           boxes.data(), max_boxes, &box_count) != 0) {
        g_ocr_error = "kylin_ocr_recognize: det failed";
        return -1;
    }

    if (box_count == 0) return 0;  // no text found

    // Step 2: For each box, crop the text region and run rec
    kylin::Image img;
    img.width = width;
    img.height = height;
    img.channels = 3;
    img.data.assign(rgb_data, rgb_data + static_cast<size_t>(width) * height * 3);

    int result_count = 0;
    for (int i = 0; i < box_count && result_count < max_results; ++i) {
        const auto& box = boxes[i];

        // Build 8-float corner array for crop_text_region
        // Order: top-left, top-right, bottom-right, bottom-left (clockwise)
        float pts[8] = {
            box.x[0], box.y[0],  // top-left
            box.x[1], box.y[1],  // top-right
            box.x[2], box.y[2],  // bottom-right
            box.x[3], box.y[3]   // bottom-left
        };

        // Crop the text region from the original image
        kylin::Image crop = kylin::crop_text_region(img, pts);

        if (crop.width <= 0 || crop.height <= 0) continue;

        // Step 3: Run rec on the crop
        char text_buf[1024];
        float rec_confidence = 0.0f;

        int ret = kylin_rec_recognize(
            handle->rec,
            crop.data.data(), crop.width, crop.height,
            text_buf, sizeof(text_buf), &rec_confidence);

        if (ret != 0 || text_buf[0] == '\0') continue;

        // Step 4: Store combined result
        auto& result = out_results[result_count];
        // Copy box (8 floats)
        result.box[0] = box.x[0]; result.box[1] = box.y[0];
        result.box[2] = box.x[1]; result.box[3] = box.y[1];
        result.box[4] = box.x[2]; result.box[5] = box.y[2];
        result.box[6] = box.x[3]; result.box[7] = box.y[3];

        // Copy text (UTF-8 + length; length is authoritative, NUL is a courtesy)
        const int n = std::min(static_cast<int>(std::strlen(text_buf)),
                               static_cast<int>(sizeof(result.text)) - 1);
        std::memcpy(result.text, text_buf, static_cast<size_t>(n));
        result.text[n] = '\0';
        result.text_len = n;

        result.confidence = rec_confidence;

        ++result_count;
    }

    *out_count = result_count;
    return 0;
}

void kylin_ocr_destroy(KylinOcr* handle) {
    if (!handle) return;
    if (handle->det) kylin_det_destroy(handle->det);
    if (handle->rec) kylin_rec_destroy(handle->rec);
    delete handle;
}

void kylin_image_rotate180(const uint8_t* src_rgb, int width, int height,
                           uint8_t* out_rgb) {
    if (!src_rgb || !out_rgb || width <= 0 || height <= 0) return;
    kylin::Image img;
    img.width = width;
    img.height = height;
    img.channels = 3;
    img.data.assign(src_rgb, src_rgb + static_cast<size_t>(width) * height * 3);
    kylin::Image dst = kylin::rotate_180(img);
    if (dst.data.size() == static_cast<size_t>(width) * height * 3) {
        std::memcpy(out_rgb, dst.data.data(), dst.data.size());
    }
}

}  // extern "C"
