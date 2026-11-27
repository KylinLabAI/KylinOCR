#include "kylin_ocr_facade.h"
#include "kylin_ocr.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <mutex>
#include <string>
#include <vector>

#if defined(_WIN32)
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Graphics.Imaging.h>
#include <winrt/Windows.Media.Ocr.h>
#endif

#if defined(KYLIN_FACADE_WITH_CLOUD)
#include "kylin_cloud.h"
#endif

namespace {

struct ProviderEntry {
    KylinOcrDescriptor descriptor;
    KylinOcrProviderVtable vtable;
    void* user_data;
    bool provider_registered;
};

struct Engine {
    KylinOcrDescriptor descriptor;
    KylinOcrProviderVtable vtable;
    void* state;
};

std::mutex g_registry_mutex;
std::vector<ProviderEntry> g_registry;
bool g_initialized = false;
bool g_registry_locked = false;

thread_local int t_error_code = KYLIN_OCR_OK;
thread_local std::string t_error_message;

void set_error(KylinOcrError code, const char* message) {
    t_error_code = static_cast<int>(code);
    t_error_message = message ? message : "";
}

void clear_error() {
    t_error_code = KYLIN_OCR_OK;
    t_error_message.clear();
}

void copy_string(char* destination, size_t capacity, const char* source) {
    if (!source || capacity == 0) return;
    std::snprintf(destination, capacity, "%s", source);
}

void set_unavailable(KylinOcrDescriptor& descriptor, const char* reason) {
    descriptor.available = 0;
    std::string full = std::string("SKIP-with-reason: ") + reason;
    copy_string(descriptor.skip_reason, sizeof(descriptor.skip_reason), full.c_str());
}

KylinOcrDescriptor make_descriptor(const char* id, const char* type,
                                   const char* name, uint32_t platforms,
                                   const char* vendor_model_id) {
    KylinOcrDescriptor descriptor{};
    copy_string(descriptor.id, sizeof(descriptor.id), id);
    copy_string(descriptor.type, sizeof(descriptor.type), type);
    copy_string(descriptor.display_name, sizeof(descriptor.display_name), name);
    descriptor.platforms = platforms;
    descriptor.payload_bytes = 0;
    descriptor.capabilities.has_bbox = 1;
    descriptor.capabilities.has_confidence = 1;
    descriptor.capabilities.is_offline = 1;
    copy_string(descriptor.capabilities.vendor_model_id,
                sizeof(descriptor.capabilities.vendor_model_id), vendor_model_id);
    copy_string(descriptor.capabilities.language_coverage,
                sizeof(descriptor.capabilities.language_coverage), "zh-Hans,en");
    return descriptor;
}

bool all_exist(const std::string& root, const char* relative) {
    return std::filesystem::exists(std::filesystem::path(root) / relative);
}

std::string model_root() {
    const char* value = std::getenv("KYLIN_OCR_MODEL_DIR");
    return value && *value ? value : std::string("models");
}

struct LocalState {
    KylinOcr* handle;
};

int local_create(void*, const KylinOcrPolicy*, void** out_state) {
    if (!out_state) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const std::string root = model_root();
    std::string det = (std::filesystem::path(root) / "det" / "ch_PP-OCRv4_det_infer.onnx").string();
    std::string rec = (std::filesystem::path(root) / "rec" / "ch_PP-OCRv4_rec_infer.onnx").string();
    std::string dict = (std::filesystem::path(root) / "rec" / "ppocr_keys_v1.txt").string();
    KylinOcr* handle = kylin_ocr_create(det.c_str(), rec.c_str(), dict.c_str());
    if (!handle) return KYLIN_OCR_ERR_IO;
    LocalState* state = new LocalState{handle};
    *out_state = state;
    return KYLIN_OCR_OK;
}

// The provider SPI create receives no implementation id, so each localAi
// implementation registers its own vtable whose create resolves that
// implementation's pinned weights from the model root. Without this, every
// localAi descriptor would silently run the PP-OCRv4 weights.
int local_create_v6(void*, const KylinOcrPolicy*, void** out_state) {
    if (!out_state) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const std::string root = model_root();
    std::string det = (std::filesystem::path(root) / "v6" / "small" / "det.onnx").string();
    std::string rec = (std::filesystem::path(root) / "v6" / "small" / "rec.onnx").string();
    std::string dict = (std::filesystem::path(root) / "v6" / "small" / "ppocr_keys_v6.txt").string();
    KylinOcr* handle = kylin_ocr_create(det.c_str(), rec.c_str(), dict.c_str());
    if (!handle) return KYLIN_OCR_ERR_IO;
    LocalState* state = new LocalState{handle};
    *out_state = state;
    return KYLIN_OCR_OK;
}

int local_recognize(void* opaque, const uint8_t* rgb, int width, int height,
                    const KylinOcrRecognizeOptions*,
                    KylinOcrBlock* out_blocks, int max_blocks, int* out_count,
                    KylinOcrSummary* out_summary) {
    if (!out_count) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    *out_count = 0;
    if (out_summary) std::memset(out_summary, 0, sizeof(*out_summary));
    LocalState* state = static_cast<LocalState*>(opaque);
    if (!state || !rgb || width <= 0 || height <= 0) return KYLIN_OCR_ERR_INVALID_ARGUMENT;

    int capacity = max_blocks > 0 ? max_blocks : 256;
    std::vector<KylinOcrResult> results;
    int count = 0;
    for (int attempt = 0; attempt < 4; ++attempt) {
        results.assign(static_cast<size_t>(capacity), KylinOcrResult{});
        if (kylin_ocr_recognize(state->handle, rgb, width, height,
                                results.data(), capacity, &count) != 0) {
            return KYLIN_OCR_ERR_INTERNAL;
        }
        if (count < capacity) break;
        capacity *= 2;
    }
    if (count < 0) return KYLIN_OCR_ERR_INTERNAL;
    if (!out_blocks || max_blocks < count) {
        *out_count = count;
        return count == 0 ? KYLIN_OCR_OK : KYLIN_OCR_ERR_BUFFER_TOO_SMALL;
    }
    for (int i = 0; i < count; ++i) {
        KylinOcrBlock& block = out_blocks[i];
        std::memset(&block, 0, sizeof(block));
        block.fields = KYLIN_OCR_FIELD_BBOX | KYLIN_OCR_FIELD_CONFIDENCE;
        std::memcpy(block.box, results[static_cast<size_t>(i)].box, sizeof(block.box));
        block.confidence = results[static_cast<size_t>(i)].confidence;
        block.text_len = std::min<int>(results[static_cast<size_t>(i)].text_len, 1023);
        std::memcpy(block.text, results[static_cast<size_t>(i)].text,
                    static_cast<size_t>(block.text_len));
    }
    *out_count = count;
    return KYLIN_OCR_OK;
}

void local_destroy(void* opaque) {
    LocalState* state = static_cast<LocalState*>(opaque);
    if (!state) return;
    if (state->handle) kylin_ocr_destroy(state->handle);
    delete state;
}

const char* local_last_error(void*) {
    return kylin_ocr_last_error_message();
}

KylinOcrProviderVtable local_vtable() {
    KylinOcrProviderVtable vtable{};
    vtable.struct_size = sizeof(vtable);
    vtable.spi_version = KYLIN_OCR_PROVIDER_SPI_VERSION;
    vtable.create = local_create;
    vtable.recognize = local_recognize;
    vtable.destroy = local_destroy;
    vtable.last_error = local_last_error;
    return vtable;
}

KylinOcrProviderVtable local_v6_vtable() {
    KylinOcrProviderVtable vtable = local_vtable();
    vtable.create = local_create_v6;
    return vtable;
}

#if defined(KYLIN_FACADE_WITH_CLOUD)
struct CloudState {
    KylinCloud* handle;
    std::string source_path;
};

void cloud_audit(const KylinCloudAuditEntry*, void*) {}

int cloud_create(void*, const KylinOcrPolicy*, void** out_state) {
    if (!out_state) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const char* profile = std::getenv("KYLIN_OCR_CLOUD_PROFILE_JSON");
    const char* source = std::getenv("KYLIN_OCR_CLOUD_SOURCE_PATH");
    if (!profile || !source) return KYLIN_OCR_ERR_UNAVAILABLE;
    KylinCloud* handle = kylin_cloud_create(profile, static_cast<int>(std::strlen(profile)));
    if (!handle) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    if (kylin_cloud_set_audit_sink(handle, cloud_audit, nullptr) != 0) {
        kylin_cloud_destroy(handle);
        return KYLIN_OCR_ERR_INTERNAL;
    }
    *out_state = new CloudState{handle, source};
    return KYLIN_OCR_OK;
}

int cloud_recognize(void* opaque, const uint8_t*, int, int,
                    const KylinOcrRecognizeOptions*, KylinOcrBlock* out_blocks,
                    int max_blocks, int* out_count, KylinOcrSummary* out_summary) {
    // The core cloud ABI consumes encoded image bytes. Encoding is owned by the
    // core provider; no wrapper ever sees an endpoint, credential or vendor
    // payload. The v1 facade keeps the RGB entry point for every type.
    if (!out_count) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    *out_count = 0;
    if (out_summary) std::memset(out_summary, 0, sizeof(*out_summary));
    CloudState* state = static_cast<CloudState*>(opaque);
    if (!state) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    return KYLIN_OCR_ERR_UNSUPPORTED;
}

void cloud_destroy(void* opaque) {
    CloudState* state = static_cast<CloudState*>(opaque);
    if (!state) return;
    kylin_cloud_destroy(state->handle);
    delete state;
}

const char* cloud_last_error(void*) { return kylin_cloud_last_error_message(); }

KylinOcrProviderVtable cloud_vtable() {
    KylinOcrProviderVtable vtable{};
    vtable.struct_size = sizeof(vtable);
    vtable.spi_version = KYLIN_OCR_PROVIDER_SPI_VERSION;
    vtable.create = cloud_create;
    vtable.recognize = cloud_recognize;
    vtable.destroy = cloud_destroy;
    vtable.last_error = cloud_last_error;
    return vtable;
}
#endif

void register_builtin(KylinOcrDescriptor descriptor, KylinOcrProviderVtable vtable) {
    ProviderEntry entry{};
    entry.descriptor = descriptor;
    entry.vtable = vtable;
    entry.provider_registered = false;
    g_registry.push_back(entry);
}

void initialize_registry() {
    if (g_initialized) return;
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    if (g_initialized) return;
    const std::string root = model_root();
    const bool v4_ready = all_exist(root, "det/ch_PP-OCRv4_det_infer.onnx") &&
                          all_exist(root, "rec/ch_PP-OCRv4_rec_infer.onnx") &&
                          all_exist(root, "rec/ppocr_keys_v1.txt");
    const bool v6_ready = all_exist(root, "v6/small/det.onnx") &&
                          all_exist(root, "v6/small/rec.onnx") &&
                          all_exist(root, "v6/small/ppocr_keys_v6.txt");
    const uint32_t desktop = KYLIN_OCR_PLATFORM_MACOS | KYLIN_OCR_PLATFORM_WINDOWS |
                             KYLIN_OCR_PLATFORM_LINUX | KYLIN_OCR_PLATFORM_IOS |
                             KYLIN_OCR_PLATFORM_ANDROID | KYLIN_OCR_PLATFORM_OHOS;

    KylinOcrProviderVtable local = local_vtable();

    KylinOcrDescriptor v4 = make_descriptor("localAi/ppocr-v4", "localAi",
        "PP-OCRv4 on-device", desktop, "ppocr-v4");
    if (v4_ready) v4.available = 1;
    else set_unavailable(v4, "pinned PP-OCRv4 assets not provisioned");
    register_builtin(v4, local);

    KylinOcrDescriptor tiny = make_descriptor("localAi/ppocr-v6-tiny", "localAi",
        "PP-OCRv6 tiny on-device", desktop, "pp-ocr-v6");
    set_unavailable(tiny, "declared-weights-missing");
    // Null create: an unavailable descriptor must not inherit a create that
    // would silently run the PP-OCRv4 weights if availability ever flips.
    register_builtin(tiny, KylinOcrProviderVtable{});

    KylinOcrDescriptor small = make_descriptor("localAi/ppocr-v6-small", "localAi",
        "PP-OCRv6 small on-device", desktop, "pp-ocr-v6");
    if (v6_ready) small.available = 1;
    else set_unavailable(small, "pinned PP-OCRv6 small assets not provisioned");
    register_builtin(small, local_v6_vtable());

    KylinOcrDescriptor medium = make_descriptor("localAi/ppocr-v6-medium", "localAi",
        "PP-OCRv6 medium on-device", desktop, "pp-ocr-v6");
    set_unavailable(medium, "declared-weights-missing");
    register_builtin(medium, KylinOcrProviderVtable{});

    const char* system_ids[] = {"system/apple-vision", "system/android-auto",
                                "system/windows-auto", "system/ohos-core-vision"};
    const char* system_names[] = {"Apple Vision", "Android auto OCR",
                                  "Windows auto OCR", "HarmonyOS Core Vision"};
    const uint32_t system_platforms[] = {
        KYLIN_OCR_PLATFORM_IOS | KYLIN_OCR_PLATFORM_MACOS,
        KYLIN_OCR_PLATFORM_ANDROID,
        KYLIN_OCR_PLATFORM_WINDOWS,
        KYLIN_OCR_PLATFORM_OHOS
    };
    for (int i = 0; i < 4; ++i) {
        KylinOcrDescriptor descriptor = make_descriptor(system_ids[i], "system",
            system_names[i], system_platforms[i], "");
        descriptor.capabilities.is_offline = 1;
        descriptor.capabilities.has_bbox = 1;
        descriptor.capabilities.has_confidence = (i == 0) ? 1 : 0;
        descriptor.capabilities.orientation_modes = (i == 0 || i == 3)
            ? (KYLIN_OCR_ORIENT_90 | KYLIN_OCR_ORIENT_180 | KYLIN_OCR_ORIENT_270)
            : KYLIN_OCR_ORIENT_180;
        set_unavailable(descriptor, "system provider not registered in this build");
        register_builtin(descriptor, KylinOcrProviderVtable{});
    }

    const char* cloud_ids[] = {"cloud/deepseek", "cloud/glm", "cloud/qwen"};
    const char* cloud_names[] = {"DeepSeek vision", "GLM-OCR", "Qwen OCR"};
    const char* cloud_models[] = {"deepseek-flash", "glm-ocr", "qwen3.5-ocr"};
    for (int i = 0; i < 3; ++i) {
        KylinOcrDescriptor descriptor = make_descriptor(cloud_ids[i], "cloud",
            cloud_names[i], 0x3fu, cloud_models[i]);
        descriptor.capabilities.is_offline = 0;
        descriptor.capabilities.has_bbox = 0;
        descriptor.capabilities.has_confidence = 0;
        descriptor.capabilities.has_usage = (i != 1) ? 1 : 0;
        set_unavailable(descriptor, "cloud facade provider not registered in this build");
        register_builtin(descriptor, KylinOcrProviderVtable{});
    }
    g_initialized = true;
}

ProviderEntry* find_entry(const char* id) {
    for (auto& entry : g_registry) {
        if (std::strcmp(entry.descriptor.id, id) == 0) return &entry;
    }
    return nullptr;
}

bool is_valid_id(const char* id) {
    if (!id) return false;
    const char* slash = std::strchr(id, '/');
    if (!slash || std::strchr(slash + 1, '/')) return false;
    const std::string type(id, static_cast<size_t>(slash - id));
    if (!(type == "system" || type == "localAi" || type == "cloud")) return false;
    for (const char* p = slash + 1; *p; ++p) {
        const char c = *p;
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) return false;
    }
    return slash[1] != '\0';
}

bool policy_valid(const KylinOcrPolicy* policy, const KylinOcrDescriptor& descriptor) {
    const uint32_t flags = policy ? policy->flags : 0;
    if ((flags & KYLIN_OCR_POLICY_ALLOW_CLOUD) &&
        (flags & KYLIN_OCR_POLICY_REQUIRE_OFFLINE)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "ALLOW_CLOUD and REQUIRE_OFFLINE conflict");
        return false;
    }
    if (std::strcmp(descriptor.type, "cloud") == 0 &&
        !(flags & KYLIN_OCR_POLICY_ALLOW_CLOUD)) {
        set_error(KYLIN_OCR_ERR_POLICY_DENIED, "cloud requires KYLIN_OCR_POLICY_ALLOW_CLOUD");
        return false;
    }
    if ((flags & KYLIN_OCR_POLICY_REQUIRE_OFFLINE) && !descriptor.capabilities.is_offline) {
        set_error(KYLIN_OCR_ERR_POLICY_DENIED, "descriptor is not offline");
        return false;
    }
    return true;
}

}  // namespace

extern "C" {

int kylin_ocr_facade_version(void) { return KYLIN_OCR_FACADE_VERSION; }

int kylin_ocr_catalog_count(void) {
    clear_error();
    initialize_registry();
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    g_registry_locked = true;
    return static_cast<int>(g_registry.size());
}

int kylin_ocr_catalog_describe(int index, KylinOcrDescriptor* out_descriptor) {
    clear_error();
    if (!out_descriptor) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "out_descriptor is NULL");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    initialize_registry();
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    g_registry_locked = true;
    if (index < 0 || index >= static_cast<int>(g_registry.size())) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "index out of range");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    *out_descriptor = g_registry[static_cast<size_t>(index)].descriptor;
    return KYLIN_OCR_OK;
}

int kylin_ocr_catalog_find(const char* descriptor_id, KylinOcrDescriptor* out_descriptor) {
    clear_error();
    if (!descriptor_id || !out_descriptor) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "descriptor_id/out_descriptor is NULL");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    initialize_registry();
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    g_registry_locked = true;
    ProviderEntry* entry = find_entry(descriptor_id);
    if (!entry) {
        set_error(KYLIN_OCR_ERR_NOT_FOUND, "unknown descriptor id");
        return KYLIN_OCR_ERR_NOT_FOUND;
    }
    *out_descriptor = entry->descriptor;
    return KYLIN_OCR_OK;
}

int kylin_ocr_engine_create(const char* type, const char* implementation_id,
                            const KylinOcrPolicy* policy, KylinOcrEngine** out_engine) {
    clear_error();
    if (!out_engine) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "out_engine is NULL");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    *out_engine = nullptr;
    if (!type || !implementation_id) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "type/implementation_id is NULL");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    if (policy && policy->struct_size != sizeof(KylinOcrPolicy)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "wrong KylinOcrPolicy struct_size");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    std::string id = std::string(type) + "/" + implementation_id;
    initialize_registry();
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    g_registry_locked = true;
    ProviderEntry* entry = find_entry(id.c_str());
    if (!entry) {
        set_error(KYLIN_OCR_ERR_NOT_FOUND, "unknown type/implementation pair");
        return KYLIN_OCR_ERR_NOT_FOUND;
    }
    if (std::strcmp(entry->descriptor.type, type) != 0) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "type does not match descriptor id");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    if (!policy_valid(policy, entry->descriptor)) return t_error_code;
    if (!entry->descriptor.available || !entry->vtable.create) {
        set_error(KYLIN_OCR_ERR_UNAVAILABLE, entry->descriptor.skip_reason);
        return KYLIN_OCR_ERR_UNAVAILABLE;
    }
    void* state = nullptr;
    int rc = entry->vtable.create(entry->user_data, policy, &state);
    if (rc != KYLIN_OCR_OK) {
        set_error(static_cast<KylinOcrError>(rc), "provider create failed");
        return rc;
    }
    Engine* engine = new Engine{entry->descriptor, entry->vtable, state};
    *out_engine = reinterpret_cast<KylinOcrEngine*>(engine);
    return KYLIN_OCR_OK;
}

int kylin_ocr_engine_recognize(KylinOcrEngine* engine,
                               const uint8_t* rgb_data, int width, int height,
                               const KylinOcrRecognizeOptions* options,
                               KylinOcrBlock* out_blocks, int max_blocks,
                               int* out_count, KylinOcrSummary* out_summary) {
    clear_error();
    if (out_count) *out_count = 0;
    if (!engine || !out_count || !rgb_data || width <= 0 || height <= 0 ||
        (max_blocks < 0) || (out_blocks && max_blocks == 0)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "invalid recognize arguments");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    if (options && options->struct_size != sizeof(KylinOcrRecognizeOptions)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "wrong options struct_size");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    if (out_summary && out_summary->struct_size != sizeof(KylinOcrSummary)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "wrong summary struct_size");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    const uint32_t summary_size = out_summary ? out_summary->struct_size : 0;
    if (out_summary) {
        std::memset(out_summary, 0, sizeof(*out_summary));
        out_summary->struct_size = summary_size;
    }
    Engine* impl = reinterpret_cast<Engine*>(engine);
    int rc = impl->vtable.recognize(impl->state, rgb_data, width, height, options,
                                    out_blocks, max_blocks, out_count, out_summary);
    if (out_summary) out_summary->struct_size = summary_size;
    if (rc != KYLIN_OCR_OK) {
        set_error(static_cast<KylinOcrError>(rc),
                  impl->vtable.last_error ? impl->vtable.last_error(impl->state)
                                          : "provider recognize failed");
        return rc;
    }
    const KylinOcrCapabilities& caps = impl->descriptor.capabilities;
    for (int i = 0; i < *out_count && out_blocks; ++i) {
        KylinOcrBlock& block = out_blocks[i];
        if (!caps.has_bbox) { std::memset(block.box, 0, sizeof(block.box)); block.fields &= ~KYLIN_OCR_FIELD_BBOX; }
        if (!caps.has_confidence) { block.confidence = 0.0f; block.fields &= ~KYLIN_OCR_FIELD_CONFIDENCE; }
        if (!caps.has_reading_order) { block.reading_order = 0; block.fields &= ~KYLIN_OCR_FIELD_READING_ORDER; }
    }
    if (out_summary && !caps.has_usage) {
        out_summary->fields &= ~KYLIN_OCR_SUMMARY_FIELD_USAGE;
        out_summary->usage_tokens = 0;
    }
    return KYLIN_OCR_OK;
}

const KylinOcrCapabilities* kylin_ocr_engine_capabilities(const KylinOcrEngine* engine) {
    clear_error();
    if (!engine) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "engine is NULL");
        return nullptr;
    }
    const Engine* impl = reinterpret_cast<const Engine*>(engine);
    return &impl->descriptor.capabilities;
}

void kylin_ocr_engine_destroy(KylinOcrEngine* engine) {
    if (!engine) return;
    Engine* impl = reinterpret_cast<Engine*>(engine);
    if (impl->vtable.destroy) impl->vtable.destroy(impl->state);
    delete impl;
}

int kylin_ocr_engine_last_error_code(void) { return t_error_code; }

const char* kylin_ocr_engine_last_error_message(void) { return t_error_message.c_str(); }

void kylin_ocr_engine_reset_last_error(void) { clear_error(); }

int kylin_ocr_register_provider(const KylinOcrDescriptor* descriptor,
                                const KylinOcrProviderVtable* vtable,
                                void* user_data) {
    clear_error();
    if (!descriptor || !vtable ||
        vtable->struct_size != sizeof(KylinOcrProviderVtable) ||
        vtable->spi_version != KYLIN_OCR_PROVIDER_SPI_VERSION ||
        !is_valid_id(descriptor->id)) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "invalid provider registration");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    initialize_registry();
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    if (g_registry_locked) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "late provider registration");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    ProviderEntry* entry = find_entry(descriptor->id);
    if (!entry) {
        ProviderEntry created{};
        created.descriptor = *descriptor;
        created.vtable = *vtable;
        created.user_data = user_data;
        created.provider_registered = true;
        g_registry.push_back(created);
        return KYLIN_OCR_OK;
    }
    if (entry->provider_registered || entry->vtable.create != nullptr) {
        set_error(KYLIN_OCR_ERR_INVALID_ARGUMENT, "duplicate provider id");
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    entry->descriptor = *descriptor;
    entry->vtable = *vtable;
    entry->user_data = user_data;
    entry->provider_registered = true;
    return KYLIN_OCR_OK;
}

}  // extern "C"
