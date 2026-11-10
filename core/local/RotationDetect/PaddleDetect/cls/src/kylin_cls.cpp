// kylin_cls.cpp — PaddleOCR direction classification implementation.
//
// Uses ONNX Runtime for inference. The cls model classifies whether
// text in an image is upright (0°) or upside-down (180°).
//
// Model: ch_ppocr_mobile_v2.0_cls.onnx (or ch_PP-OCRv4_cls_infer.onnx)
// Input:  [1, 3, 48, 192] (batch, channel, height, width)
// Output: [1, 2] → argmax → 0 (0°) or 1 (180°)
// Preproc: resize to 48×192, normalize (mean=0.5, std=0.5), CHW transpose
//
// See kylin_cls.h for the public C API.
#include "kylin_cls.h"
#include "kylin_abi.h"
#include "kylin_image.h"

#include <onnxruntime_cxx_api.h>
#include "kylin_ort_path.h"
#include <vector>
#include <array>
#include <string>
#include <memory>
#include <new>

struct KylinCls {
    Ort::Env env;
    Ort::Session session{nullptr};

    explicit KylinCls(OrtLoggingLevel level)
        : env(level, "kylin_cls") {}
};

// PaddleOCR cls standard input size and normalization
static constexpr int CLS_HEIGHT = 48;
static constexpr int CLS_WIDTH = 192;
static constexpr float MEAN[3] = {0.5f, 0.5f, 0.5f};
static constexpr float STD[3]  = {0.5f, 0.5f, 0.5f};

extern "C" {

// Thread-local last-error buffer (kylin-sdk-architecture.md §2.2).
static thread_local std::string g_cls_error;

const char* kylin_cls_last_error_message(void) {
    return g_cls_error.c_str();
}

int kylin_cls_abi_version(void) {
    return KYLIN_ABI_VERSION_MAJOR;
}

void kylin_cls_reset_last_error(void) {
    g_cls_error.clear();
}

KylinCls* kylin_cls_create(const char* model_path) {
    if (!model_path) {
        g_cls_error = "kylin_cls_create: null model_path";
        return nullptr;
    }

    auto* engine = new (std::nothrow) KylinCls(ORT_LOGGING_LEVEL_WARNING);
    if (!engine) {
        g_cls_error = "kylin_cls_create: out of memory";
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
        g_cls_error = "kylin_cls_create: failed to load ONNX session";
        delete engine;
        return nullptr;
    }
    return engine;
}

int kylin_cls_classify(KylinCls* handle,
                         const uint8_t* rgb_data,
                         int width, int height) {
    if (!handle || !rgb_data || width <= 0 || height <= 0) {
        g_cls_error = "kylin_cls_classify: invalid arguments";
        return -1;
    }

    // --- Preprocess: resize → normalize → CHW tensor ---
    kylin::Image img;
    img.width = width;
    img.height = height;
    img.channels = 3;
    img.data.assign(rgb_data, rgb_data + static_cast<size_t>(width) * height * 3);

    auto resized = kylin::resize_bilinear(img, CLS_WIDTH, CLS_HEIGHT);
    auto tensor_data = kylin::to_chw_normalized(resized, MEAN, STD);

    // --- Run inference ---
    std::array<int64_t, 4> shape = {1, 3, CLS_HEIGHT, CLS_WIDTH};
    auto mem_info = Ort::MemoryInfo::CreateCpu(
        OrtArenaAllocator, OrtMemTypeDefault);

    Ort::Value input = Ort::Value::CreateTensor<float>(
        mem_info, tensor_data.data(), tensor_data.size(),
        shape.data(), shape.size());

    // Get input/output names dynamically (varies by model version)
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
        g_cls_error = "kylin_cls_classify: session run failed";
        return -1;
    }

    // --- Postprocess: argmax over [1, 2] output ---
    if (outputs.empty()) {
        g_cls_error = "kylin_cls_classify: empty output";
        return -1;
    }

    auto& out_tensor = outputs[0];
    auto type_shape = out_tensor.GetTensorTypeAndShapeInfo();
    auto out_shape = type_shape.GetShape();

    // Output shape should be [1, 2] or [2]
    float* out_data = out_tensor.GetTensorMutableData<float>();
    int num_classes = static_cast<int>(out_shape.back());

    if (num_classes < 2) {
        g_cls_error = "kylin_cls_classify: unexpected output shape";
        return -1;
    }

    // argmax: 0 = 0° (upright), 1 = 180° (upside-down)
    return (out_data[0] >= out_data[1]) ? 0 : 1;
}

void kylin_cls_destroy(KylinCls* handle) {
    delete handle;
}

}  // extern "C"
