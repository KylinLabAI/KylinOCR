// main.cpp — core_only_cpp example: run the Kylin cls engine on a single image.
//
// Demonstrates the zero-wrapper C ABI path: include <kylin_cls.h>, call
// kylin_cls_create / kylin_cls_classify / kylin_cls_destroy. The engine is
// direction classification (0° upright vs 180° upside-down).
//
// Build against the staged install prefix (see README.md):
//   python3 scripts/build.py build --platform <slug> --lang cpp
//   g++ main.cpp -o cls_demo \
//     -I../../build/<slug>/release/stage/include \
//     -L../../build/<slug>/release/stage/lib -lkylin_ocr -lkylin_cls
//
// Usage:
//   ./cls_demo <path-to-image> [<cls-model.onnx>]
#include <cstdio>
#include <cstdlib>

#include <kylin_cls.h>

namespace {
// A minimal RGB (HWC) view holder. This is just a demo; replace with your own
// image decode (stb_image, Pillow, CoreGraphics, etc.).
struct RawImage {
    unsigned char* rgb = nullptr;
    int width = 0;
    int height = 0;
};

// Load a tiny raw RGB file stored as: width,height (plain ints) then RGB data.
// Kept trivial so the demo has no hard image-library dependency.
bool loadRawRgb(const char* path, RawImage* out) {
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    if (std::fread(&out->width, sizeof(out->width), 1, f) != 1 ||
        std::fread(&out->height, sizeof(out->height), 1, f) != 1) {
        std::fclose(f);
        return false;
    }
    const long n = static_cast<long>(out->width) * out->height * 3;
    if (n <= 0) {
        std::fclose(f);
        return false;
    }
    out->rgb = static_cast<unsigned char*>(std::malloc(n));
    if (!out->rgb) {
        std::fclose(f);
        return false;
    }
    const bool ok = std::fread(out->rgb, 1, n, f) == static_cast<size_t>(n);
    std::fclose(f);
    return ok;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <image> [<cls-model.onnx>]\n", argv[0]);
        return 2;
    }
    const char* image_path = argv[1];
    const char* model_path =
        argc >= 3 ? argv[2] : "ch_ppocr_mobile_v2.0_cls.onnx";

    RawImage img;
    if (!loadRawRgb(image_path, &img)) {
        std::fprintf(stderr, "error: cannot load raw RGB image '%s'\n", image_path);
        return 1;
    }

    KylinCls* cls = kylin_cls_create(model_path);
    if (!cls) {
        std::fprintf(stderr, "error: kylin_cls_create failed (model '%s')\n", model_path);
        std::free(img.rgb);
        return 1;
    }

    const int label = kylin_cls_classify(cls, img.rgb, img.width, img.height);
    if (label < 0) {
        std::fprintf(stderr, "error: kylin_cls_classify failed\n");
        kylin_cls_destroy(cls);
        std::free(img.rgb);
        return 1;
    }

    std::printf("label=%d %s\n", label,
                label == 1 ? "(180, rotate before OCR)" : "(0, upright)");

    kylin_cls_destroy(cls);
    std::free(img.rgb);
    return 0;
}