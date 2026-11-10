// kylin_rec.cpp — PaddleOCR text recognition implementation (SVTR-LCNet).
//
// Uses ONNX Runtime for inference with CTC greedy decoding.
// Recognizes text from a cropped text region image (provided by det).
//
// Model: ch_PP-OCRv4_rec_infer.onnx (SVTR-LCNet)
// Input:  [1, 3, 48, W] — height fixed at 48, width dynamic (aspect-ratio
//         preserving, capped at max_width)
// Output: [1, seq_len, num_classes] → CTC greedy decode → text string
// Preproc: resize height to 48, width = 48 × (img_w / img_h) capped at max,
//          normalize (mean=0.5, std=0.5), CHW transpose
// Postproc: softmax → argmax per timestep → CTC decode (skip blanks and
//           consecutive duplicates) → map indices to dictionary characters
//
// See kylin_rec.h for the public C API.
#include "kylin_rec.h"
#include "kylin_abi.h"
#include "kylin_image.h"
#include "kylin_ort_path.h"

#include <onnxruntime_cxx_api.h>
#include <vector>
#include <string>
#include <fstream>
#include <array>
#include <cstring>
#include <cmath>
#include <algorithm>
#include <memory>
#include <new>

struct KylinRec {
    Ort::Env env;
    Ort::Session session{nullptr};
    std::vector<std::string> dict;  // character dictionary (index 0 = CTC blank)

    explicit KylinRec(OrtLoggingLevel level)
        : env(level, "kylin_rec") {}
};

// PaddleOCR rec standard parameters
static constexpr int REC_HEIGHT = 48;
// Input width follows the crop's aspect ratio (the exported graph has a
// dynamic width axis). The cap only exists to bound latency; capping it
// aggressively — PaddleOCR's 320 — squeezes a full-width document line
// (≈800 px wide, 48 UTF-8 bytes per block) into unreadable glyphs.
static constexpr int REC_MAX_WIDTH = 1600;
static constexpr float MEAN[3] = {0.5f, 0.5f, 0.5f};
static constexpr float STD[3]  = {0.5f, 0.5f, 0.5f};

/// Load the PaddleOCR dictionary file (one character per line, UTF-8).
/// A CTC blank token is inserted at index 0 (PaddleOCR convention).
static bool load_dict(const char* path, std::vector<std::string>& dict) {
    std::ifstream file(path);
    if (!file.is_open()) return false;

    dict.clear();
    dict.emplace_back("<blank>");  // CTC blank at index 0

    std::string line;
    while (std::getline(file, line)) {
        // Strip trailing \r for Windows-format files
        if (!line.empty() && line.back() == '\r') line.pop_back();
        dict.push_back(line);
    }
    return true;
}

/// True when a row already holds a probability distribution. The pinned
/// PP-OCRv4 rec export ends in Softmax, so its output *is* post-softmax; other
/// exports stop at logits. Applying softmax twice collapses every
/// per-character probability to ~1/num_classes (observed 0.0004 vs ~0.9).
static bool row_is_probability(const float* row, int num_classes) {
    float sum = 0.0f;
    for (int i = 0; i < num_classes; ++i) {
        if (row[i] < 0.0f || row[i] > 1.0f) return false;
        sum += row[i];
    }
    return std::fabs(sum - 1.0f) <= 0.05f;
}

/// Return the argmax index of one timestep and its probability.
static void softmax_argmax(const float* row, int num_classes,
                           bool already_probability,
                           int& out_idx, float& out_prob) {
    // Numerical stability: subtract max
    float max_val = row[0];
    for (int i = 1; i < num_classes; ++i) {
        if (row[i] > max_val) max_val = row[i];
    }

    float sum = 0.0f;
    std::vector<float> probs(num_classes);
    for (int i = 0; i < num_classes; ++i) {
        probs[i] = already_probability ? row[i] : std::exp(row[i] - max_val);
        sum += probs[i];
    }

    int max_idx = 0;
    float max_prob = probs[0];
    for (int i = 1; i < num_classes; ++i) {
        if (probs[i] > max_prob) {
            max_prob = probs[i];
            max_idx = i;
        }
    }

    out_idx = max_idx;
    out_prob = (sum > 0.f) ? (max_prob / sum) : 0.f;
}

extern "C" {

// Thread-local last-error buffer (kylin-sdk-architecture.md §2.2).
static thread_local std::string g_rec_error;

const char* kylin_rec_last_error_message(void) {
    return g_rec_error.c_str();
}

int kylin_rec_abi_version(void) {
    return KYLIN_ABI_VERSION_MAJOR;
}

void kylin_rec_reset_last_error(void) {
    g_rec_error.clear();
}

KylinRec* kylin_rec_create(const char* model_path, const char* dict_path) {
    if (!model_path || !dict_path) {
        g_rec_error = "kylin_rec_create: null model_path or dict_path";
        return nullptr;
    }

    auto* engine = new (std::nothrow) KylinRec(ORT_LOGGING_LEVEL_WARNING);
    if (!engine) {
        g_rec_error = "kylin_rec_create: out of memory";
        return nullptr;
    }

    // Load dictionary
    if (!load_dict(dict_path, engine->dict)) {
        g_rec_error = "kylin_rec_create: failed to load dictionary";
        delete engine;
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
        g_rec_error = "kylin_rec_create: failed to load ONNX session or dict";
        delete engine;
        return nullptr;
    }
    return engine;
}

int kylin_rec_recognize(KylinRec* handle,
                          const uint8_t* rgb_data,
                          int width, int height,
                          char* out_text, int out_text_size,
                          float* out_confidence) {
    if (!handle || !rgb_data || !out_text || out_text_size <= 0) {
        g_rec_error = "kylin_rec_recognize: invalid arguments";
        return -1;
    }
    if (width <= 0 || height <= 0) {
        g_rec_error = "kylin_rec_recognize: invalid image dimensions";
        return -1;
    }

    out_text[0] = '\0';

    // --- Preprocess: resize preserving aspect ratio ---
    float aspect = static_cast<float>(width) / height;
    int rec_w = static_cast<int>(REC_HEIGHT * aspect);
    rec_w = std::min(rec_w, REC_MAX_WIDTH);
    rec_w = std::max(rec_w, 1);  // at least 1 pixel wide

    kylin::Image img;
    img.width = width;
    img.height = height;
    img.channels = 3;
    img.data.assign(rgb_data, rgb_data + static_cast<size_t>(width) * height * 3);

    auto resized = kylin::resize_bilinear(img, rec_w, REC_HEIGHT);
    auto tensor_data = kylin::to_chw_normalized(resized, MEAN, STD);

    // --- Run inference ---
    std::array<int64_t, 4> shape = {1, 3, REC_HEIGHT, rec_w};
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
        g_rec_error = "kylin_rec_recognize: session run failed";
        return -1;
    }

    if (outputs.empty()) {
        g_rec_error = "kylin_rec_recognize: empty output";
        return -1;
    }

    // --- Get output shape [1, seq_len, num_classes] ---
    auto& out_tensor = outputs[0];
    auto type_shape = out_tensor.GetTensorTypeAndShapeInfo();
    auto out_shape = type_shape.GetShape();

    // seq_len is the second dimension (or first if batch is squeezed)
    int seq_len = 0;
    int num_classes = 0;
    if (out_shape.size() == 3) {
        seq_len = static_cast<int>(out_shape[1]);
        num_classes = static_cast<int>(out_shape[2]);
    } else if (out_shape.size() == 2) {
        seq_len = static_cast<int>(out_shape[0]);
        num_classes = static_cast<int>(out_shape[1]);
    } else {
        g_rec_error = "kylin_rec_recognize: unexpected output shape";
        return -1;
    }

    if (seq_len <= 0 || num_classes <= 0) {
        g_rec_error = "kylin_rec_recognize: non-positive seq_len/num_classes";
        return -1;
    }

    float* out_data = out_tensor.GetTensorMutableData<float>();

    // Decided once from the first timestep: the pinned export is post-softmax.
    const bool output_is_probability = row_is_probability(out_data, num_classes);

    // --- CTC greedy decode ---
    std::string result;
    float total_conf = 0.0f;
    int char_count = 0;
    int prev_idx = -1;  // previous decoded index (for CTC duplicate removal)

    for (int t = 0; t < seq_len; ++t) {
        const float* row = out_data + t * num_classes;

        int max_idx = 0;
        float max_prob = 0.0f;
        softmax_argmax(row, num_classes, output_is_probability, max_idx, max_prob);

        // CTC: skip blank (index 0) and consecutive duplicates
        if (max_idx != 0 && max_idx != prev_idx) {
            if (max_idx < static_cast<int>(handle->dict.size())) {
                result += handle->dict[max_idx];
            }
            total_conf += max_prob;
            ++char_count;
        }
        prev_idx = max_idx;
    }

    // --- Output ---
    if (out_confidence) {
        *out_confidence = (char_count > 0) ? (total_conf / char_count) : 0.0f;
    }

    // Copy to output buffer (null-terminated)
    int copy_len = std::min(static_cast<int>(result.size()), out_text_size - 1);
    std::memcpy(out_text, result.data(), copy_len);
    out_text[copy_len] = '\0';

    return 0;
}

void kylin_rec_destroy(KylinRec* handle) {
    delete handle;
}

}  // extern "C"
