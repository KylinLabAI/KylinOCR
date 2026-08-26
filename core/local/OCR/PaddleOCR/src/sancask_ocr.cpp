// sancask_ocr.cpp — combined OCR pipeline (det + rec).
//
// Orchestrates the full PaddleOCR flow:
//   1. Run det → get text boxes
//   2. For each box, crop the text region from the original image
//   3. Run rec on each crop → get text + confidence
//   4. Combine into SancaskOcrResult
//
// See sancask_ocr.h for the public C API.
#include "sancask_ocr.h"
#include "sancask_det.h"
#include "sancask_rec.h"
#include "sancask_image.h"
#include "sancask_geometry.h"
#include "sancask_log.h"

#include <memory>
#include <vector>
#include <cstring>
#include <cmath>
#include <algorithm>

struct SancaskOcr {
    SancaskDet* det = nullptr;
    SancaskRec* rec = nullptr;
};

extern "C" {

SancaskOcr* sancask_ocr_create(const char* det_model_path,
                                const char* rec_model_path,
                                const char* dict_path) {
    // Initialize unified local-file logger (skills/logger-architect contract).
    sancask::log_init("sancask-ocr-engine");
    sancask::log_info("ocr", "engine create", {
        {"det_model_path", det_model_path ? det_model_path : ""},
        {"rec_model_path", rec_model_path ? rec_model_path : ""},
    });
    if (!det_model_path || !rec_model_path || !dict_path) return nullptr;

    auto* engine = new (std::nothrow) SancaskOcr();
    if (!engine) return nullptr;

    engine->det = sancask_det_create(det_model_path);
    if (!engine->det) {
        delete engine;
        return nullptr;
    }

    engine->rec = sancask_rec_create(rec_model_path, dict_path);
    if (!engine->rec) {
        sancask_det_destroy(engine->det);
        delete engine;
        return nullptr;
    }

    return engine;
}

int sancask_ocr_recognize(SancaskOcr* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          SancaskOcrResult* out_results, int max_results,
                          int* out_count) {
    if (!handle || !rgb_data || !out_results || !out_count ||
        width <= 0 || height <= 0 || max_results <= 0) {
        if (out_count) *out_count = 0;
        return -1;
    }
    *out_count = 0;

    // Step 1: Detect text boxes
    // Allocate enough space for detected boxes
    const int max_boxes = std::min(max_results, 256);
    std::vector<SancaskTextBox> boxes(max_boxes);
    int box_count = 0;

    if (sancask_det_detect(handle->det, rgb_data, width, height,
                           boxes.data(), max_boxes, &box_count) != 0) {
        return -1;
    }

    if (box_count == 0) return 0;  // no text found

    // Step 2: For each box, crop the text region and run rec
    sancask::Image img;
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
        sancask::Image crop = sancask::crop_text_region(img, pts);

        if (crop.width <= 0 || crop.height <= 0) continue;

        // Step 3: Run rec on the crop
        char text_buf[1024];
        float rec_confidence = 0.0f;

        int ret = sancask_rec_recognize(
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

        // Copy text
        std::strncpy(result.text, text_buf, sizeof(result.text) - 1);
        result.text[sizeof(result.text) - 1] = '\0';

        result.confidence = rec_confidence;

        ++result_count;
    }

    *out_count = result_count;
    return 0;
}

void sancask_ocr_destroy(SancaskOcr* handle) {
    if (!handle) return;
    if (handle->det) sancask_det_destroy(handle->det);
    if (handle->rec) sancask_rec_destroy(handle->rec);
    delete handle;
}

}  // extern "C"
