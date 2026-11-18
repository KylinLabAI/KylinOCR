// JNI shim for the generic OCR facade. No OCR logic: every call delegates to
// the core C ABI declared in core/facade/include/kylin_ocr_facade.h.
#include <jni.h>
#include <cstdint>
#include <string>
#include <vector>
#include "kylin_ocr_facade.h"

namespace {
std::string to_string(JNIEnv* env, jstring value) {
    const char* chars = env->GetStringUTFChars(value, nullptr);
    std::string result = chars ? chars : "";
    if (chars) env->ReleaseStringUTFChars(value, chars);
    return result;
}

jstring row(JNIEnv* env, const KylinOcrDescriptor& descriptor) {
    std::string value = std::string(descriptor.id) + '\x1f' + descriptor.type + '\x1f' +
                        (descriptor.available ? "1" : "0") + '\x1f' + descriptor.skip_reason;
    return env->NewStringUTF(value.c_str());
}
}  // namespace

extern "C" {

JNIEXPORT jobjectArray JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_facadeCatalog(JNIEnv* env, jclass) {
    const int count = kylin_ocr_catalog_count();
    jclass string_class = env->FindClass("java/lang/String");
    jobjectArray result = env->NewObjectArray(count, string_class, nullptr);
    for (int index = 0; index < count; ++index) {
        KylinOcrDescriptor descriptor{};
        if (kylin_ocr_catalog_describe(index, &descriptor) == KYLIN_OCR_OK) {
            env->SetObjectArrayElement(result, index, row(env, descriptor));
        }
    }
    return result;
}

JNIEXPORT jlong JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_facadeCreate(
        JNIEnv* env, jclass, jstring jtype, jstring jid) {
    const std::string type = to_string(env, jtype);
    const std::string id = to_string(env, jid);
    KylinOcrPolicy policy{};
    policy.struct_size = sizeof(policy);
    KylinOcrEngine* engine = nullptr;
    if (kylin_ocr_engine_create(type.c_str(), id.c_str(), &policy, &engine) != KYLIN_OCR_OK) {
        return 0;
    }
    return reinterpret_cast<jlong>(engine);
}

JNIEXPORT jobjectArray JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_facadeRecognize(
        JNIEnv* env, jclass, jlong handle, jbyteArray jrgb, jint width,
        jint height, jint max_blocks) {
    const jsize length = env->GetArrayLength(jrgb);
    std::vector<uint8_t> rgb(static_cast<size_t>(length));
    env->GetByteArrayRegion(jrgb, 0, length, reinterpret_cast<jbyte*>(rgb.data()));
    std::vector<KylinOcrBlock> blocks(static_cast<size_t>(max_blocks));
    int count = 0;
    const int rc = kylin_ocr_engine_recognize(
        reinterpret_cast<KylinOcrEngine*>(handle), rgb.data(), width, height,
        nullptr, blocks.data(), max_blocks, &count, nullptr);
    jclass string_class = env->FindClass("java/lang/String");
    if (rc != KYLIN_OCR_OK) {
        return env->NewObjectArray(0, string_class, nullptr);
    }
    jobjectArray result = env->NewObjectArray(count, string_class, nullptr);
    for (int index = 0; index < count; ++index) {
        std::string text(blocks[static_cast<size_t>(index)].text,
                         static_cast<size_t>(blocks[static_cast<size_t>(index)].text_len));
        env->SetObjectArrayElement(result, index, env->NewStringUTF(text.c_str()));
    }
    return result;
}

JNIEXPORT void JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_facadeDestroy(JNIEnv*, jclass, jlong handle) {
    kylin_ocr_engine_destroy(reinterpret_cast<KylinOcrEngine*>(handle));
}

JNIEXPORT jstring JNICALL
Java_tech_kylinlab_kylin_ocr_KylinNative_facadeLastError(JNIEnv* env, jclass) {
    return env->NewStringUTF(kylin_ocr_engine_last_error_message());
}

}  // extern "C"
