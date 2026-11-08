// kylin_jni.cpp — thin JNI bridge over the KylinOCR C ABI.
//
// All image data crosses the boundary as raw RGB HWC uint8 (width * height * 3);
// jnigraphics is deliberately NOT used. Bitmap → RGB conversion happens in
// Kotlin (KylinImage.fromBitmap, copyPixelsToBuffer), so this file only
// marshals buffers and forwards calls.
//
// Function names are the JNI mangling of:
//   tech.kylinlab.kylin.ocr.KylinNative.<method>
// (KylinNative is a Kotlin object, so `thiz` is a jobject.)
#include <jni.h>

#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "kylin_cls.h"
#include "kylin_det.h"
#include "kylin_ocr.h"
#include "kylin_rec.h"

namespace {

// Copies the caller's ByteArray into a native RGB buffer. An empty array stays
// empty and is rejected by the core, which is the desired hard failure.
std::vector<uint8_t> read_rgb(JNIEnv* env, jbyteArray array) {
    std::vector<uint8_t> rgb;
    if (array == nullptr) return rgb;
    const jsize length = env->GetArrayLength(array);
    rgb.resize(static_cast<size_t>(length));
    if (length > 0) {
        env->GetByteArrayRegion(array, 0, length,
                                reinterpret_cast<jbyte*>(rgb.data()));
    }
    return rgb;
}

jstring to_jstring(JNIEnv* env, const char* text) {
    return env->NewStringUTF(text != nullptr ? text : "");
}

// UTF-8 bytes -> Java String. `length` is authoritative (C `text_len`), never a
// NUL scan. OCR text is BMP-only in practice; NewStringUTF covers that.
jstring bytes_to_jstring(JNIEnv* env, const char* data, size_t length) {
    std::string text(data, length);
    return env->NewStringUTF(text.c_str());
}

std::string read_string(JNIEnv* env, jstring value) {
    if (value == nullptr) return std::string();
    const char* utf = env->GetStringUTFChars(value, nullptr);
    std::string out(utf != nullptr ? utf : "");
    if (utf != nullptr) env->ReleaseStringUTFChars(value, utf);
    return out;
}

}  // namespace

extern "C" {

// ===================================================================
//  cls — direction classification (kylin_cls.h)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_clsCreate(
    JNIEnv* env, jobject, jstring modelPath) {
    const std::string path = read_string(env, modelPath);
    return reinterpret_cast<jlong>(kylin_cls_create(path.c_str()));
}

JNIEXPORT jint JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_clsClassify(
    JNIEnv* env, jobject, jlong handle, jbyteArray rgb,
    jint width, jint height) {
    if (handle == 0) return -1;
    const std::vector<uint8_t> pixels = read_rgb(env, rgb);
    if (pixels.empty()) return -1;
    return kylin_cls_classify(reinterpret_cast<KylinCls*>(handle),
                              pixels.data(), width, height);
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_clsDestroy(
    JNIEnv*, jobject, jlong handle) {
    kylin_cls_destroy(reinterpret_cast<KylinCls*>(handle));
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_clsLastError(JNIEnv* env, jobject) {
    return to_jstring(env, kylin_cls_last_error_message());
}

// ===================================================================
//  det — text detection (kylin_det.h)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_detCreate(
    JNIEnv* env, jobject, jstring modelPath) {
    const std::string path = read_string(env, modelPath);
    return reinterpret_cast<jlong>(kylin_det_create(path.c_str()));
}

// Returns [count * 9] floats: x0,y0,x1,y1,x2,y2,x3,y3,score per box.
JNIEXPORT jfloatArray JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_detDetect(
    JNIEnv* env, jobject, jlong handle, jbyteArray rgb,
    jint width, jint height, jint maxBoxes) {
    if (handle == 0 || maxBoxes <= 0) return nullptr;
    const std::vector<uint8_t> pixels = read_rgb(env, rgb);
    if (pixels.empty()) return nullptr;

    std::vector<KylinTextBox> boxes(static_cast<size_t>(maxBoxes));
    int count = 0;
    const int status = kylin_det_detect(
        reinterpret_cast<KylinDet*>(handle), pixels.data(), width, height,
        boxes.data(), maxBoxes, &count);
    if (status != 0) return nullptr;
    if (count < 0) count = 0;
    if (count > maxBoxes) count = maxBoxes;

    const jsize total = static_cast<jsize>(count) * 9;
    jfloatArray result = env->NewFloatArray(total);
    if (result == nullptr || total == 0) return result;

    std::vector<float> flat(static_cast<size_t>(total));
    for (int i = 0; i < count; ++i) {
        const KylinTextBox& box = boxes[static_cast<size_t>(i)];
        float* p = &flat[static_cast<size_t>(i) * 9];
        p[0] = box.x[0];
        p[1] = box.y[0];
        p[2] = box.x[1];
        p[3] = box.y[1];
        p[4] = box.x[2];
        p[5] = box.y[2];
        p[6] = box.x[3];
        p[7] = box.y[3];
        p[8] = box.score;
    }
    env->SetFloatArrayRegion(result, 0, total, flat.data());
    return result;
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_detDestroy(
    JNIEnv*, jobject, jlong handle) {
    kylin_det_destroy(reinterpret_cast<KylinDet*>(handle));
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_detLastError(JNIEnv* env, jobject) {
    return to_jstring(env, kylin_det_last_error_message());
}

// ===================================================================
//  rec — text recognition (kylin_rec.h)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_recCreate(
    JNIEnv* env, jobject, jstring modelPath, jstring dictPath) {
    const std::string model = read_string(env, modelPath);
    const std::string dict = read_string(env, dictPath);
    return reinterpret_cast<jlong>(kylin_rec_create(model.c_str(), dict.c_str()));
}

// rec has no `text_len`: the C contract writes NUL-terminated UTF-8 within the
// caller's window, so the length is the bounded prefix of that window.
JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_recRecognize(
    JNIEnv* env, jobject, jlong handle, jbyteArray rgb,
    jint width, jint height, jint outCapacity, jfloatArray outConf) {
    if (handle == 0 || outCapacity <= 0) return nullptr;
    const std::vector<uint8_t> pixels = read_rgb(env, rgb);
    if (pixels.empty()) return nullptr;

    std::vector<char> text(static_cast<size_t>(outCapacity), '\0');
    float confidence = 0.0f;
    const int status = kylin_rec_recognize(
        reinterpret_cast<KylinRec*>(handle), pixels.data(), width, height,
        text.data(), outCapacity, &confidence);

    if (outConf != nullptr && env->GetArrayLength(outConf) >= 1) {
        env->SetFloatArrayRegion(outConf, 0, 1, &confidence);
    }
    if (status != 0) return nullptr;

    const size_t length = strnlen(text.data(), static_cast<size_t>(outCapacity));
    return bytes_to_jstring(env, text.data(), length);
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_recDestroy(
    JNIEnv*, jobject, jlong handle) {
    kylin_rec_destroy(reinterpret_cast<KylinRec*>(handle));
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_recLastError(JNIEnv* env, jobject) {
    return to_jstring(env, kylin_rec_last_error_message());
}

// ===================================================================
//  ocr — combined det + rec pipeline (kylin_ocr.h)
// ===================================================================

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_ocrCreate(
    JNIEnv* env, jobject, jstring detModelPath, jstring recModelPath,
    jstring dictPath) {
    const std::string det = read_string(env, detModelPath);
    const std::string rec = read_string(env, recModelPath);
    const std::string dict = read_string(env, dictPath);
    return reinterpret_cast<jlong>(
        kylin_ocr_create(det.c_str(), rec.c_str(), dict.c_str()));
}

// Fills caller-allocated arrays:
//   outTexts[count]  — UTF-8 text decoded with the authoritative text_len
//   outBoxes[count*8] — 4 corner points per result
//   outConf[count]   — recognition confidence per result
// Returns the result count, or -1 on error.
JNIEXPORT jint JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_ocrRecognize(
    JNIEnv* env, jobject, jlong handle, jbyteArray rgb,
    jint width, jint height, jint maxResults, jobjectArray outTexts,
    jfloatArray outBoxes, jfloatArray outConf) {
    if (handle == 0 || maxResults <= 0) return -1;
    const std::vector<uint8_t> pixels = read_rgb(env, rgb);
    if (pixels.empty()) return -1;

    std::vector<KylinOcrResult> results(static_cast<size_t>(maxResults));
    int count = 0;
    const int status = kylin_ocr_recognize(
        reinterpret_cast<KylinOcr*>(handle), pixels.data(), width, height,
        results.data(), maxResults, &count);
    if (status != 0) return -1;
    if (count < 0) count = 0;
    if (count > maxResults) count = maxResults;

    const jsize textSlots = outTexts != nullptr ? env->GetArrayLength(outTexts) : 0;
    for (int i = 0; i < count; ++i) {
        const KylinOcrResult& result = results[static_cast<size_t>(i)];
        int textLength = result.text_len;
        if (textLength < 0) textLength = 0;
        if (textLength > static_cast<int>(sizeof(result.text))) {
            textLength = static_cast<int>(sizeof(result.text));
        }

        if (outBoxes != nullptr) {
            const jsize boxOffset = static_cast<jsize>(i) * 8;
            if (boxOffset + 8 <= env->GetArrayLength(outBoxes)) {
                env->SetFloatArrayRegion(outBoxes, boxOffset, 8, result.box);
            }
        }
        if (outConf != nullptr) {
            if (i < env->GetArrayLength(outConf)) {
                env->SetFloatArrayRegion(outConf, i, 1, &result.confidence);
            }
        }
        if (outTexts != nullptr && i < textSlots) {
            jstring text = bytes_to_jstring(env, result.text,
                                            static_cast<size_t>(textLength));
            env->SetObjectArrayElement(outTexts, i, text);
            env->DeleteLocalRef(text);
        }
    }
    return count;
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_ocrDestroy(
    JNIEnv*, jobject, jlong handle) {
    kylin_ocr_destroy(reinterpret_cast<KylinOcr*>(handle));
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_ocrLastError(JNIEnv* env, jobject) {
    return to_jstring(env, kylin_ocr_last_error_message());
}

// ===================================================================
//  rotation — core compute only (kylin_image_rotate180)
// ===================================================================

JNIEXPORT jbyteArray JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_rotate180(
    JNIEnv* env, jobject, jbyteArray rgb, jint width, jint height) {
    const std::vector<uint8_t> pixels = read_rgb(env, rgb);
    if (width <= 0 || height <= 0 ||
        pixels.size() != static_cast<size_t>(width) * static_cast<size_t>(height) * 3) {
        return env->NewByteArray(0);
    }

    std::vector<uint8_t> rotated(pixels.size());
    kylin_image_rotate180(pixels.data(), width, height, rotated.data());

    jbyteArray result = env->NewByteArray(static_cast<jsize>(rotated.size()));
    if (result != nullptr) {
        env->SetByteArrayRegion(result, 0, static_cast<jsize>(rotated.size()),
                                reinterpret_cast<const jbyte*>(rotated.data()));
    }
    return result;
}

}  // extern "C"
