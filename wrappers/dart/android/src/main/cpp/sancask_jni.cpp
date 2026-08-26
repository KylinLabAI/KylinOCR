// sancask_jni.cpp — JNI bridge for Android.
//
// Wraps the cross-platform C API (sancask_cls + sancask_det + sancask_rec +
// sancask_ocr) so Kotlin (SanCaskOcrCore.kt) can call it via
// System.loadLibrary("sancask_ocr_jni").
//
// Functions exposed:
//   - cls  : direction classification (0°/180°)
//   - det  : text detection (returns bounding boxes)
//   - rec  : text recognition (single-line crop → text)
//   - ocr  : combined det + rec pipeline (full image → boxed text results)
//
// Converts Android Bitmap (ARGB_8888) → RGB HWC uint8 buffer, then passes
// to the C API. All heavy lifting is in the C++ core; this file only does
// pixel extraction and JNI marshalling.
#include <jni.h>
#include <android/bitmap.h>
#include <algorithm>
#include <cstring>
#include <vector>
#include <cstdint>

#include "sancask_cls.h"
#include "sancask_det.h"
#include "sancask_rec.h"
#include "sancask_ocr.h"

namespace {

/// Convert an Android Bitmap (ARGB_8888) to RGB HWC uint8 buffer.
/// Returns true on success; fills `out_rgb`, `out_width`, `out_height`.
/// Caller must ensure bitmap is non-null. Bitmap pixels are locked/unlocked
/// internally.
bool bitmap_to_rgb(JNIEnv* env, jobject bitmap,
                   std::vector<uint8_t>& out_rgb,
                   int& out_width, int& out_height) {
    out_rgb.clear();
    out_width = 0;
    out_height = 0;

    if (!bitmap) return false;

    AndroidBitmapInfo info;
    if (AndroidBitmap_getInfo(env, bitmap, &info) != ANDROID_BITMAP_RESULT_SUCCESS) {
        return false;
    }
    if (info.format != ANDROID_BITMAP_FORMAT_RGBA_8888) {
        // Only ARGB_8888 bitmaps are supported
        return false;
    }

    void* pixels = nullptr;
    if (AndroidBitmap_lockPixels(env, bitmap, &pixels) != ANDROID_BITMAP_RESULT_SUCCESS) {
        return false;
    }

    const int width = static_cast<int>(info.width);
    const int height = static_cast<int>(info.height);
    const int pixel_count = width * height;

    out_rgb.resize(static_cast<size_t>(pixel_count) * 3);
    const uint32_t* argb = static_cast<uint32_t*>(pixels);
    for (int i = 0; i < pixel_count; ++i) {
        out_rgb[i * 3]     = (argb[i] >> 16) & 0xFF;  // R
        out_rgb[i * 3 + 1] = (argb[i] >> 8)  & 0xFF;  // G
        out_rgb[i * 3 + 2] =  argb[i]        & 0xFF;  // B
    }

    AndroidBitmap_unlockPixels(env, bitmap);

    out_width = width;
    out_height = height;
    return true;
}

}  // namespace

extern "C" {

// ===================================================================
//  cls (direction classification, RotationDetect/PaddleDetect)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeClsCreate(
    JNIEnv* env, jclass, jstring modelPath) {
    const char* path = env->GetStringUTFChars(modelPath, nullptr);
    auto* handle = sancask_cls_create(path);
    env->ReleaseStringUTFChars(modelPath, path);
    return reinterpret_cast<jlong>(handle);
}

JNIEXPORT jint JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeClsClassify(
    JNIEnv* env, jclass, jlong handle, jobject bitmap) {
    if (!handle) return -1;

    std::vector<uint8_t> rgb;
    int width = 0, height = 0;
    if (!bitmap_to_rgb(env, bitmap, rgb, width, height)) {
        return -1;
    }

    return sancask_cls_classify(
        reinterpret_cast<SancaskCls*>(handle), rgb.data(), width, height);
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeClsDestroy(
    JNIEnv*, jclass, jlong handle) {
    sancask_cls_destroy(reinterpret_cast<SancaskCls*>(handle));
}

// ===================================================================
//  det (text detection, PaddleOCR DB)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeDetCreate(
    JNIEnv* env, jclass, jstring modelPath) {
    const char* path = env->GetStringUTFChars(modelPath, nullptr);
    auto* handle = sancask_det_create(path);
    env->ReleaseStringUTFChars(modelPath, path);
    return reinterpret_cast<jlong>(handle);
}

// Returns a float array of [n_boxes, 9] where each box is:
//   [x0,y0, x1,y1, x2,y2, x3,y3, score]
// (4 corner points clockwise from top-left + detection confidence).
// Returns null on error or empty array when no text is detected.
JNIEXPORT jfloatArray JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeDetDetect(
    JNIEnv* env, jclass, jlong handle, jobject bitmap) {
    if (!handle) return nullptr;

    std::vector<uint8_t> rgb;
    int width = 0, height = 0;
    if (!bitmap_to_rgb(env, bitmap, rgb, width, height)) {
        return nullptr;
    }

    const int max_boxes = 256;
    std::vector<SancaskTextBox> boxes(max_boxes);
    int box_count = 0;

    int ret = sancask_det_detect(
        reinterpret_cast<SancaskDet*>(handle),
        rgb.data(), width, height,
        boxes.data(), max_boxes, &box_count);
    if (ret != 0 || box_count <= 0) {
        return env->NewFloatArray(0);
    }

    // Flatten: each box → 9 floats (8 coords + score)
    const int floats_per_box = 9;
    const jsize total = box_count * floats_per_box;
    jfloatArray result = env->NewFloatArray(total);
    if (!result) return nullptr;

    std::vector<float> flat(static_cast<size_t>(total));
    for (int i = 0; i < box_count; ++i) {
        const auto& b = boxes[i];
        float* p = &flat[i * floats_per_box];
        p[0] = b.x[0]; p[1] = b.y[0];  // top-left
        p[2] = b.x[1]; p[3] = b.y[1];  // top-right
        p[4] = b.x[2]; p[5] = b.y[2];  // bottom-right
        p[6] = b.x[3]; p[7] = b.y[3];  // bottom-left
        p[8] = b.score;                // detection confidence
    }

    env->SetFloatArrayRegion(result, 0, total, flat.data());
    return result;
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeDetDestroy(
    JNIEnv*, jclass, jlong handle) {
    sancask_det_destroy(reinterpret_cast<SancaskDet*>(handle));
}

// ===================================================================
//  rec (text recognition, SVTR-LCNet)
//  Used for single-line text crops (output of det).
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeRecCreate(
    JNIEnv* env, jclass, jstring modelPath, jstring dictPath) {
    const char* mpath = env->GetStringUTFChars(modelPath, nullptr);
    const char* dpath = env->GetStringUTFChars(dictPath, nullptr);
    auto* handle = sancask_rec_create(mpath, dpath);
    env->ReleaseStringUTFChars(modelPath, mpath);
    env->ReleaseStringUTFChars(dictPath, dpath);
    return reinterpret_cast<jlong>(handle);
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeRecRecognize(
    JNIEnv* env, jclass, jlong handle, jobject bitmap, jfloatArray outConf) {
    if (!handle) return env->NewStringUTF("");

    std::vector<uint8_t> rgb;
    int width = 0, height = 0;
    if (!bitmap_to_rgb(env, bitmap, rgb, width, height)) {
        return env->NewStringUTF("");
    }

    // Recognize
    char text_buf[4096];
    float confidence = 0.0f;
    int ret = sancask_rec_recognize(
        reinterpret_cast<SancaskRec*>(handle),
        rgb.data(), width, height,
        text_buf, sizeof(text_buf), &confidence);

    if (outConf && env->GetArrayLength(outConf) >= 1) {
        jfloat conf = confidence;
        env->SetFloatArrayRegion(outConf, 0, 1, &conf);
    }

    if (ret != 0) {
        return env->NewStringUTF("");
    }
    return env->NewStringUTF(text_buf);
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeRecDestroy(
    JNIEnv*, jclass, jlong handle) {
    sancask_rec_destroy(reinterpret_cast<SancaskRec*>(handle));
}

// ===================================================================
//  ocr (combined det + rec pipeline)
//  Full image → boxed text results (text + 4-point box + confidence).
//  This is the standard PaddleOCR flow: det detects text boxes, each box
//  is cropped and sent to rec, results are combined.
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeOcrCreate(
    JNIEnv* env, jclass,
    jstring detModelPath, jstring recModelPath, jstring dictPath) {
    const char* dmpath = env->GetStringUTFChars(detModelPath, nullptr);
    const char* rmpath = env->GetStringUTFChars(recModelPath, nullptr);
    const char* dpath   = env->GetStringUTFChars(dictPath, nullptr);
    auto* handle = sancask_ocr_create(dmpath, rmpath, dpath);
    env->ReleaseStringUTFChars(detModelPath, dmpath);
    env->ReleaseStringUTFChars(recModelPath, rmpath);
    env->ReleaseStringUTFChars(dictPath, dpath);
    return reinterpret_cast<jlong>(handle);
}

// Returns combined OCR results as parallel arrays:
//   - boxes : float[max_results * 8]  — 4 points per box (x0,y0,x1,y1,x2,y2,x3,y3)
//   - texts : String[max_results]    — recognized text per box
//   - confs : float[max_results]     — recognition confidence per box
//
// To avoid returning complex objects, we return a single flat float array
// containing all box coordinates + confidences interleaved per result, and
// fill a String[] with the recognized texts. Caller passes both arrays in.
//
// Format of returned float array (length = result_count * 9):
//   per result: [x0,y0, x1,y1, x2,y2, x3,y3, confidence]
//
// Returns: actual result count (≥0), or -1 on error.
JNIEXPORT jint JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeOcrRecognize(
    JNIEnv* env, jclass,
    jlong handle, jobject bitmap,
    jfloatArray outBoxesAndConfs, jobjectArray outTexts, jint maxResults) {
    if (!handle || maxResults <= 0) return -1;

    std::vector<uint8_t> rgb;
    int width = 0, height = 0;
    if (!bitmap_to_rgb(env, bitmap, rgb, width, height)) {
        return -1;
    }

    const int max_res = std::min(static_cast<int>(maxResults), 256);
    std::vector<SancaskOcrResult> results(max_res);
    int result_count = 0;

    int ret = sancask_ocr_recognize(
        reinterpret_cast<SancaskOcr*>(handle),
        rgb.data(), width, height,
        results.data(), max_res, &result_count);
    if (ret != 0) {
        return -1;
    }
    if (result_count <= 0) {
        return 0;
    }

    // Fill outBoxesAndConfs (size = result_count * 9) if provided
    if (outBoxesAndConfs) {
        const jsize total = result_count * 9;
        if (env->GetArrayLength(outBoxesAndConfs) >= total) {
            std::vector<float> flat(static_cast<size_t>(total));
            for (int i = 0; i < result_count; ++i) {
                const auto& r = results[i];
                float* p = &flat[i * 9];
                p[0] = r.box[0]; p[1] = r.box[1];  // top-left
                p[2] = r.box[2]; p[3] = r.box[3];  // top-right
                p[4] = r.box[4]; p[5] = r.box[5];  // bottom-right
                p[6] = r.box[6]; p[7] = r.box[7];  // bottom-left
                p[8] = r.confidence;
            }
            env->SetFloatArrayRegion(outBoxesAndConfs, 0, total, flat.data());
        }
    }

    // Fill outTexts (String[result_count]) if provided
    if (outTexts) {
        jsize text_arr_len = env->GetArrayLength(outTexts);
        for (int i = 0; i < result_count && i < text_arr_len; ++i) {
            jstring js = env->NewStringUTF(results[i].text);
            env->SetObjectArrayElement(outTexts, i, js);
            env->DeleteLocalRef(js);
        }
    }

    return result_count;
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_sancask_ocr_SanCaskOcrCore_nativeOcrDestroy(
    JNIEnv*, jclass, jlong handle) {
    sancask_ocr_destroy(reinterpret_cast<SancaskOcr*>(handle));
}

}  // extern "C"
