// kylin_det.cpp — PaddleOCR text detection implementation (DB algorithm).
//
// Uses ONNX Runtime for inference. The DB (Differentiable Binarization)
// model outputs a segmentation map; postprocessing converts it to text boxes.
//
// Model: ch_PP-OCRv4_det_infer.onnx
// Input:  [1, 3, H, W] — RGB image, resized so long side ≤ 960,
//         padded to multiple of 32, normalized (ImageNet mean/std).
// Output: [1, 1, H/4, W/4] — segmentation map (text probability per pixel).
//
// Postprocessing (no OpenCV):
//   1. Sigmoid → threshold (0.3) → binary map
//   2. Upsample to model input size (nearest neighbor)
//   3. Map back to original image coordinates
//   4. Find connected components (flood-fill BFS)
//   5. For each component: compute minAreaRect (rotating calipers on convex hull)
//   6. Unclip (expand) each box by 1.5× ratio
//   7. Return 4-point boxes
//
// See kylin_det.h for the public C API.
#include "kylin_det.h"
#include "kylin_abi.h"
#include "kylin_image.h"
#include "kylin_geometry.h"
#include "kylin_ort_path.h"

#include <onnxruntime_cxx_api.h>
#include <vector>
#include <queue>
#include <array>
#include <cmath>
#include <algorithm>
#include <memory>
#include <string>
#include <new>

struct KylinDet {
    Ort::Env env;
    Ort::Session session{nullptr};

    explicit KylinDet(OrtLoggingLevel level)
        : env(level, "kylin_det") {}
};

// --- DB postprocessing parameters ---
static constexpr float DET_THRESHOLD = 0.3f;      // binarization threshold
static constexpr int   DET_MAX_SIDE  = 960;       // max image side after resize
static constexpr int   DET_MIN_AREA  = 16;        // min component area (pixels)
static constexpr float DET_UNCLIP_RATIO = 1.6f;   // box expansion ratio
static constexpr float DET_BOX_MIN_SCORE = 0.5f;  // min mean-probability to keep

// ImageNet normalization (standard for PaddleOCR det)
static constexpr float MEAN[3] = {0.485f, 0.456f, 0.406f};
static constexpr float STD[3]  = {0.229f, 0.224f, 0.225f};

extern "C" {

// Thread-local last-error buffer (kylin-sdk-architecture.md §2.2).
static thread_local std::string g_det_error;

const char* kylin_det_last_error_message(void) {
    return g_det_error.c_str();
}

int kylin_det_abi_version(void) {
    return KYLIN_ABI_VERSION_MAJOR;
}

void kylin_det_reset_last_error(void) {
    g_det_error.clear();
}

KylinDet* kylin_det_create(const char* model_path) {
    if (!model_path) {
        g_det_error = "kylin_det_create: null model_path";
        return nullptr;
    }

    auto* engine = new (std::nothrow) KylinDet(ORT_LOGGING_LEVEL_WARNING);
    if (!engine) {
        g_det_error = "kylin_det_create: out of memory";
        return nullptr;
    }

    Ort::SessionOptions opts;
    opts.SetIntraOpNumThreads(1);
    opts.SetGraphOptimizationLevel(
        GraphOptimizationLevel::ORT_ENABLE_ALL);

    try {
        const auto ort_path = kylin::kylin_to_ort_path(model_path);
        engine->session = Ort::Session(engine->env, ort_path.c_str(), opts);
    } catch (...) {
        g_det_error = "kylin_det_create: failed to load ONNX session";
        delete engine;
        return nullptr;
    }
    return engine;
}

// -------------------------------------------------------------------
//  Postprocessing helpers
// -------------------------------------------------------------------

/// Find connected components in a binary map using BFS flood fill.
/// Returns a label map (0 = background, 1..N = component IDs).
static int find_connected_components(
    const std::vector<uint8_t>& bin_map, int width, int height,
    std::vector<int>& labels) {
    labels.assign(static_cast<size_t>(width) * height, 0);
    int current_label = 0;

    const int dx4[] = {-1, 1, 0, 0};
    const int dy4[] = {0, 0, -1, 1};

    for (int i = 0; i < width * height; ++i) {
        if (bin_map[i] == 0 || labels[i] != 0) continue;

        ++current_label;
        std::queue<int> q;
        q.push(i);
        labels[i] = current_label;

        while (!q.empty()) {
            const int idx = q.front();
            q.pop();
            const int x = idx % width;
            const int y = idx / width;

            for (int d = 0; d < 4; ++d) {
                const int nx = x + dx4[d];
                const int ny = y + dy4[d];
                if (nx < 0 || nx >= width || ny < 0 || ny >= height) continue;
                const int nidx = ny * width + nx;
                if (bin_map[nidx] != 0 && labels[nidx] == 0) {
                    labels[nidx] = current_label;
                    q.push(nidx);
                }
            }
        }
    }
    return current_label;
}

/// Collect the pixels of every component in a single pass.
static void collect_component_pixels(
    const std::vector<int>& labels, int width, int height, int num_components,
    std::vector<std::vector<kylin::Point>>& pixels) {
    pixels.assign(static_cast<size_t>(num_components) + 1, {});
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const int label = labels[y * width + x];
            if (label > 0) {
                pixels[static_cast<size_t>(label)].push_back(
                    {static_cast<float>(x), static_cast<float>(y)});
            }
        }
    }
}

int kylin_det_detect(KylinDet* handle,
                       const uint8_t* rgb_data,
                       int width, int height,
                       KylinTextBox* out_boxes, int max_boxes,
                       int* out_count) {
    if (!handle || !rgb_data || !out_boxes || !out_count || width <= 0 || height <= 0) {
        g_det_error = "kylin_det_detect: invalid arguments";
        if (out_count) *out_count = 0;
        return -1;
    }
    *out_count = 0;

    // --- Preprocessing: resize to max side 960, pad to multiple of 32 ---
    const float ratio = std::min(
        static_cast<float>(DET_MAX_SIDE) / std::max(width, height), 1.0f);
    int new_w = static_cast<int>(width * ratio);
    int new_h = static_cast<int>(height * ratio);
    // Round up to multiple of 32
    new_w = ((new_w + 31) / 32) * 32;
    new_h = ((new_h + 31) / 32) * 32;
    new_w = std::max(new_w, 32);
    new_h = std::max(new_h, 32);

    kylin::Image img;
    img.width = width;
    img.height = height;
    img.channels = 3;
    img.data.assign(rgb_data, rgb_data + static_cast<size_t>(width) * height * 3);

    auto resized = kylin::resize_bilinear(img, new_w, new_h);
    auto tensor_data = kylin::to_chw_normalized(resized, MEAN, STD);

    // --- Run inference ---
    std::array<int64_t, 4> shape = {1, 3, new_h, new_w};
    auto mem_info = Ort::MemoryInfo::CreateCpu(
        OrtArenaAllocator, OrtMemTypeDefault);

    Ort::Value input = Ort::Value::CreateTensor<float>(
        mem_info, tensor_data.data(), tensor_data.size(),
        shape.data(), shape.size());

    Ort::AllocatorWithDefaultOptions allocator;
    auto input_name_alloc = handle->session.GetInputNameAllocated(0, allocator);
    auto output_name_alloc = handle->session.GetOutputNameAllocated(0, allocator);
    const char* input_names[] = {input_name_alloc.get()};
    const char* output_names[] = {output_name_alloc.get()};

    std::vector<Ort::Value> outputs;
    try {
        outputs = handle->session.Run(
            Ort::RunOptions{nullptr},
            input_names, &input, 1,
            output_names, 1);
    } catch (...) {
        g_det_error = "kylin_det_detect: session run failed";
        return -1;
    }
    if (outputs.empty()) {
        g_det_error = "kylin_det_detect: empty output";
        return -1;
    }

    // --- Get output shape [1, 1, H_out, W_out] ---
    auto& out_tensor = outputs[0];
    auto type_shape = out_tensor.GetTensorTypeAndShapeInfo();
    auto out_shape = type_shape.GetShape();

    // Expected: [1, 1, H_out, W_out] or [1, H_out, W_out]
    int out_h = 0, out_w = 0;
    if (out_shape.size() == 4) {
        out_h = static_cast<int>(out_shape[2]);
        out_w = static_cast<int>(out_shape[3]);
    } else if (out_shape.size() == 3) {
        out_h = static_cast<int>(out_shape[1]);
        out_w = static_cast<int>(out_shape[2]);
    } else {
        g_det_error = "kylin_det_detect: unexpected output shape";
        return -1;
    }
    if (out_h <= 0 || out_w <= 0) {
        g_det_error = "kylin_det_detect: non-positive output size";
        return -1;
    }

    const float* seg_data = out_tensor.GetTensorData<float>();

    // --- Postprocessing ---

    // Step 1: the segmentation map is expected as probabilities. The pinned
    // PP-OCRv4 export already ends in Sigmoid (`sigmoid_0.tmp_0`), so its
    // output *is* a probability map — applying Sigmoid a second time maps
    // every background pixel to ~0.5 and merges the whole page into one blob.
    // Older exports stop at logits, so decide from the tensor range once.
    bool output_is_probability = true;
    for (int i = 0; i < out_w * out_h; ++i) {
        if (seg_data[i] < 0.0f || seg_data[i] > 1.0f) {
            output_is_probability = false;
            break;
        }
    }

    // Step 2: upsample to the original image size (nearest neighbour),
    // keeping the probability so each box can be scored, then binarize.
    std::vector<float> full_prob(static_cast<size_t>(width) * height, 0.0f);
    std::vector<uint8_t> full_bin(static_cast<size_t>(width) * height, 0);
    for (int y = 0; y < height; ++y) {
        const int sy = std::min(y * out_h / height, out_h - 1);
        for (int x = 0; x < width; ++x) {
            const int sx = std::min(x * out_w / width, out_w - 1);
            const float raw = seg_data[sy * out_w + sx];
            const float prob = output_is_probability
                                   ? raw
                                   : 1.0f / (1.0f + std::exp(-raw));
            const size_t index = static_cast<size_t>(y) * width + x;
            full_prob[index] = prob;
            full_bin[index] = (prob > DET_THRESHOLD) ? 1 : 0;
        }
    }

    // Step 3: Find connected components
    std::vector<int> labels;
    const int num_components = find_connected_components(full_bin, width, height, labels);

    std::vector<std::vector<kylin::Point>> component_pixels;
    collect_component_pixels(labels, width, height, num_components, component_pixels);

    // Step 4: For each component, compute minAreaRect + unclip
    int box_count = 0;
    for (int label = 1; label <= num_components && box_count < max_boxes; ++label) {
        const auto& pixels = component_pixels[static_cast<size_t>(label)];
        if (static_cast<int>(pixels.size()) < DET_MIN_AREA) continue;

        // Compute minAreaRect
        kylin::RotatedRect rect = kylin::min_area_rect(pixels);

        // Box score: mean segmentation probability over the component, which
        // is what "how sure is the model that this is text" means for DB.
        float score_sum = 0.0f;
        for (const auto& pixel : pixels) {
            score_sum += full_prob[static_cast<size_t>(pixel.y) * width +
                                   static_cast<size_t>(pixel.x)];
        }
        const float score = score_sum / static_cast<float>(pixels.size());
        if (score < DET_BOX_MIN_SCORE) continue;

        // Unclip (expand) the box
        kylin::Point corners[4];
        for (int i = 0; i < 4; ++i) corners[i] = rect.corners[i];
        kylin::unclip_box(corners, DET_UNCLIP_RATIO);

        // Order corners clockwise from top-left
        kylin::order_points_clockwise(corners);

        // Clip to image bounds
        for (int i = 0; i < 4; ++i) {
            corners[i].x = std::clamp(corners[i].x, 0.0f, static_cast<float>(width - 1));
            corners[i].y = std::clamp(corners[i].y, 0.0f, static_cast<float>(height - 1));
        }

        // Filter: skip boxes that are too small after unclip
        const float box_w = std::sqrt(
            (corners[1].x - corners[0].x) * (corners[1].x - corners[0].x) +
            (corners[1].y - corners[0].y) * (corners[1].y - corners[0].y));
        const float box_h = std::sqrt(
            (corners[3].x - corners[0].x) * (corners[3].x - corners[0].x) +
            (corners[3].y - corners[0].y) * (corners[3].y - corners[0].y));
        if (box_w < 3.0f || box_h < 3.0f) continue;

        // Store result
        auto& box = out_boxes[box_count];
        for (int i = 0; i < 4; ++i) {
            box.x[i] = corners[i].x;
            box.y[i] = corners[i].y;
        }
        box.score = score;
        ++box_count;
    }

    *out_count = box_count;
    return 0;
}

void kylin_det_destroy(KylinDet* handle) {
    delete handle;
}

}  // extern "C"
