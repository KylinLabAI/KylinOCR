#include "kylin_ocr_facade.h"
#include "kylin_ocr.h"
#include "kylin_log.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <string>
#include <vector>

#if defined(_WIN32)
#include <process.h>
#include <windows.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Graphics.Imaging.h>
#include <winrt/Windows.Media.Ocr.h>
#else
#include <sys/wait.h>
#include <unistd.h>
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

std::atomic<uint64_t> g_temp_counter{0};

void append_be32(std::vector<uint8_t>& out, uint32_t value) {
    out.push_back(static_cast<uint8_t>(value >> 24));
    out.push_back(static_cast<uint8_t>(value >> 16));
    out.push_back(static_cast<uint8_t>(value >> 8));
    out.push_back(static_cast<uint8_t>(value));
}

uint32_t crc32_bytes(const uint8_t* data, size_t length) {
    static uint32_t table[256] = {};
    static bool initialized = false;
    if (!initialized) {
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t value = i;
            for (int bit = 0; bit < 8; ++bit) {
                value = (value & 1u) ? (0xedb88320u ^ (value >> 1)) : (value >> 1);
            }
            table[i] = value;
        }
        initialized = true;
    }
    uint32_t crc = 0xffffffffu;
    for (size_t i = 0; i < length; ++i) {
        crc = table[(crc ^ data[i]) & 0xffu] ^ (crc >> 8);
    }
    return crc ^ 0xffffffffu;
}

void append_png_chunk(std::vector<uint8_t>& png, const char* type,
                      const std::vector<uint8_t>& payload) {
    const uint8_t* type_bytes = reinterpret_cast<const uint8_t*>(type);
    append_be32(png, static_cast<uint32_t>(payload.size()));
    png.insert(png.end(), type_bytes, type_bytes + 4);
    png.insert(png.end(), payload.begin(), payload.end());
    std::vector<uint8_t> crc_bytes(type_bytes, type_bytes + 4);
    crc_bytes.insert(crc_bytes.end(), payload.begin(), payload.end());
    append_be32(png, crc32_bytes(crc_bytes.data(), crc_bytes.size()));
}

// Minimal PNG encoder for the facade's RGB entry point. Stored DEFLATE blocks
// avoid pulling an image SDK into core; the bytes are only handed to core/cloud.
std::vector<uint8_t> encode_rgb_png(const uint8_t* rgb, int width, int height) {
    if (!rgb || width <= 0 || height <= 0 || width > 16384 || height > 16384) {
        return {};
    }
    const size_t row_bytes = static_cast<size_t>(width) * 3u;
    const size_t filtered_size = row_bytes * static_cast<size_t>(height) +
                                 static_cast<size_t>(height);
    std::vector<uint8_t> filtered;
    filtered.reserve(filtered_size);
    for (int y = 0; y < height; ++y) {
        filtered.push_back(0);
        const uint8_t* row = rgb + static_cast<size_t>(y) * row_bytes;
        filtered.insert(filtered.end(), row, row + row_bytes);
    }

    std::vector<uint8_t> zlib_bytes{0x78, 0x01};
    for (size_t offset = 0; offset < filtered.size(); offset += 65535) {
        const size_t length = std::min<size_t>(65535, filtered.size() - offset);
        const uint8_t final = (offset + length >= filtered.size()) ? 1 : 0;
        zlib_bytes.push_back(final);
        zlib_bytes.push_back(0);
        const uint16_t len = static_cast<uint16_t>(length);
        zlib_bytes.push_back(static_cast<uint8_t>(len & 0xffu));
        zlib_bytes.push_back(static_cast<uint8_t>(len >> 8));
        const uint16_t inverse = static_cast<uint16_t>(~len);
        zlib_bytes.push_back(static_cast<uint8_t>(inverse & 0xffu));
        zlib_bytes.push_back(static_cast<uint8_t>(inverse >> 8));
        zlib_bytes.insert(zlib_bytes.end(), filtered.begin() + offset,
                          filtered.begin() + offset + length);
    }
    uint32_t a = 1;
    uint32_t b = 0;
    for (uint8_t byte : filtered) {
        a = (a + byte) % 65521u;
        b = (b + a) % 65521u;
    }
    append_be32(zlib_bytes, (b << 16) | a);

    std::vector<uint8_t> png{137, 80, 78, 71, 13, 10, 26, 10};
    std::vector<uint8_t> ihdr;
    append_be32(ihdr, static_cast<uint32_t>(width));
    append_be32(ihdr, static_cast<uint32_t>(height));
    ihdr.push_back(8);
    ihdr.push_back(2);
    ihdr.push_back(0);
    ihdr.push_back(0);
    ihdr.push_back(0);
    append_png_chunk(png, "IHDR", ihdr);
    append_png_chunk(png, "IDAT", zlib_bytes);
    append_png_chunk(png, "IEND", {});
    return png;
}

void append_utf8(std::string& value, uint32_t code_point) {
    if (code_point < 0x80) {
        value.push_back(static_cast<char>(code_point));
    } else if (code_point < 0x800) {
        value.push_back(static_cast<char>(0xc0 | (code_point >> 6)));
        value.push_back(static_cast<char>(0x80 | (code_point & 0x3f)));
    } else if (code_point < 0x10000) {
        value.push_back(static_cast<char>(0xe0 | (code_point >> 12)));
        value.push_back(static_cast<char>(0x80 | ((code_point >> 6) & 0x3f)));
        value.push_back(static_cast<char>(0x80 | (code_point & 0x3f)));
    } else {
        value.push_back(static_cast<char>(0xf0 | (code_point >> 18)));
        value.push_back(static_cast<char>(0x80 | ((code_point >> 12) & 0x3f)));
        value.push_back(static_cast<char>(0x80 | ((code_point >> 6) & 0x3f)));
        value.push_back(static_cast<char>(0x80 | (code_point & 0x3f)));
    }
}

bool hex_quad(const std::string& json, size_t offset, uint32_t& value) {
    if (offset + 4 > json.size()) return false;
    value = 0;
    for (size_t i = 0; i < 4; ++i) {
        const char c = json[offset + i];
        uint32_t digit = 0;
        if (c >= '0' && c <= '9') digit = static_cast<uint32_t>(c - '0');
        else if (c >= 'a' && c <= 'f') digit = static_cast<uint32_t>(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') digit = static_cast<uint32_t>(c - 'A' + 10);
        else return false;
        value = (value << 4) | digit;
    }
    return true;
}

std::string json_string_at(const std::string& json, size_t opening_quote) {
    std::string value;
    for (size_t i = opening_quote + 1; i < json.size(); ++i) {
        const char c = json[i];
        if (c == '"') return value;
        if (c == '\\' && i + 1 < json.size()) {
            const char escaped = json[++i];
            if (escaped == 'n') value.push_back('\n');
            else if (escaped == 'r') value.push_back('\r');
            else if (escaped == 't') value.push_back('\t');
            else if (escaped == 'u') {
                uint32_t code_point = 0;
                if (!hex_quad(json, i + 1, code_point)) return {};
                i += 4;
                if (code_point >= 0xd800 && code_point <= 0xdbff &&
                    i + 6 < json.size() && json[i + 1] == '\\' && json[i + 2] == 'u') {
                    uint32_t low = 0;
                    if (hex_quad(json, i + 3, low) && low >= 0xdc00 && low <= 0xdfff) {
                        code_point = 0x10000 + ((code_point - 0xd800) << 10) + (low - 0xdc00);
                        i += 6;
                    }
                }
                append_utf8(value, code_point);
            } else if (escaped == '"' || escaped == '\\') {
                value.push_back(escaped);
            } else {
                value.push_back(escaped);
            }
        } else {
            value.push_back(c);
        }
    }
    return {};
}

std::string json_string_field(const std::string& json, const char* field) {
    const std::string key = std::string("\"") + field + "\"";
    const size_t key_pos = json.find(key);
    if (key_pos == std::string::npos) return {};
    const size_t colon = json.find(':', key_pos + key.size());
    if (colon == std::string::npos) return {};
    const size_t quote = json.find('"', colon + 1);
    if (quote == std::string::npos) return {};
    return json_string_at(json, quote);
}

std::vector<std::string> bridge_text_blocks(const std::string& output) {
    std::vector<std::string> texts;
    const size_t blocks = output.find("\"blocks\"");
    if (blocks == std::string::npos) return texts;
    const size_t end = output.find(']', blocks);
    size_t cursor = blocks;
    while (true) {
        const size_t text = output.find("\"text\"", cursor);
        if (text == std::string::npos || (end != std::string::npos && text >= end)) break;
        const size_t colon = output.find(':', text + 6);
        const size_t quote = colon == std::string::npos
            ? std::string::npos : output.find('"', colon + 1);
        if (quote == std::string::npos) break;
        texts.push_back(json_string_at(output, quote));
        cursor = quote + 1;
    }
    return texts;
}

std::vector<std::string> split_command(const std::string& command) {
    std::vector<std::string> tokens;
    std::string current;
    bool quoted = false;
    for (char c : command) {
        if (c == '"') {
            quoted = !quoted;
        } else if ((c == ' ' || c == '\t') && !quoted) {
            if (!current.empty()) tokens.push_back(current);
            current.clear();
        } else {
            current.push_back(c);
        }
    }
    if (!current.empty()) tokens.push_back(current);
    return tokens;
}

std::string quote_windows_token(const std::string& token) {
    std::string quoted = "\"";
    for (char c : token) {
        if (c == '"') quoted += "\\\"";
        else quoted.push_back(c);
    }
    quoted += "\"";
    return quoted;
}

bool run_system_bridge(const std::string& command, const std::vector<uint8_t>& png,
                       std::string& output, std::string& error) {
    std::vector<std::string> tokens = split_command(command);
    if (tokens.empty()) {
        error = "system bridge command has no executable token";
        return false;
    }
    const long process_id =
#if defined(_WIN32)
        _getpid();
#else
        static_cast<long>(getpid());
#endif
    const auto tick = std::chrono::steady_clock::now().time_since_epoch().count();
    std::filesystem::path work_dir;
    for (int attempt = 0; attempt < 100; ++attempt) {
        const std::string name = "kylinocr-system-" + std::to_string(process_id) +
            "-" + std::to_string(tick) + "-" +
            std::to_string(g_temp_counter.fetch_add(1) + 1);
        std::error_code create_error;
        const std::filesystem::path candidate = std::filesystem::temp_directory_path() / name;
        if (std::filesystem::create_directory(candidate, create_error) && !create_error) {
            work_dir = candidate;
            break;
        }
    }
    if (work_dir.empty()) {
        error = "cannot create an exclusive system temp directory";
        return false;
    }
    const std::filesystem::path image_path = work_dir / "image.png";
    {
        std::ofstream file(image_path, std::ios::binary);
        if (!file) {
            error = "cannot write bridge image to the system temp folder";
            std::error_code cleanup_error;
            std::filesystem::remove_all(work_dir, cleanup_error);
            return false;
        }
        file.write(reinterpret_cast<const char*>(png.data()),
                   static_cast<std::streamsize>(png.size()));
    }
    std::string command_line;
    for (size_t i = 0; i < tokens.size(); ++i) {
        if (i) command_line.push_back(' ');
        command_line += quote_windows_token(tokens[i]);
    }
    command_line += " " + quote_windows_token(image_path.string());

    bool ok = false;
#if defined(_WIN32)
    SECURITY_ATTRIBUTES attributes{};
    attributes.nLength = sizeof(attributes);
    attributes.bInheritHandle = TRUE;
    HANDLE read_handle = nullptr;
    HANDLE write_handle = nullptr;
    if (!CreatePipe(&read_handle, &write_handle, &attributes, 0)) {
        error = "cannot create system bridge output pipe";
    } else {
        SetHandleInformation(read_handle, HANDLE_FLAG_INHERIT, 0);
        STARTUPINFOA startup{};
        startup.cb = sizeof(startup);
        startup.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
        startup.wShowWindow = SW_HIDE;
        startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
        startup.hStdOutput = write_handle;
        startup.hStdError = write_handle;
        PROCESS_INFORMATION process{};
        std::vector<char> mutable_command(command_line.begin(), command_line.end());
        mutable_command.push_back('\0');
        if (!CreateProcessA(nullptr, mutable_command.data(), nullptr, nullptr, TRUE,
                            CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process)) {
            error = "cannot start system bridge (CreateProcessA failed)";
        } else {
            CloseHandle(write_handle);
            write_handle = nullptr;
            char buffer[4096];
            DWORD read = 0;
            while (ReadFile(read_handle, buffer, sizeof(buffer), &read, nullptr) &&
                   read > 0) {
                output.append(buffer, static_cast<size_t>(read));
            }
            WaitForSingleObject(process.hProcess, INFINITE);
            DWORD exit_code = 1;
            GetExitCodeProcess(process.hProcess, &exit_code);
            ok = exit_code == 0;
            if (!ok) error = "system bridge exited with code " + std::to_string(exit_code);
            CloseHandle(process.hThread);
            CloseHandle(process.hProcess);
        }
        if (write_handle) CloseHandle(write_handle);
        CloseHandle(read_handle);
    }
#else
    std::vector<std::string> exec_args = tokens;
    const std::string image_argument = image_path.string();
    exec_args.push_back(image_argument);
    std::vector<char*> argv;
    for (auto& argument : exec_args) argv.push_back(const_cast<char*>(argument.c_str()));
    argv.push_back(nullptr);
    int pipe_handles[2];
    if (pipe(pipe_handles) != 0) {
        error = "cannot create system bridge output pipe";
    } else {
        const pid_t child = fork();
        if (child == 0) {
            dup2(pipe_handles[1], STDOUT_FILENO);
            dup2(pipe_handles[1], STDERR_FILENO);
            close(pipe_handles[0]);
            close(pipe_handles[1]);
            execvp(argv[0], argv.data());
            _exit(127);
        }
        close(pipe_handles[1]);
        char buffer[4096];
        ssize_t read;
        while ((read = ::read(pipe_handles[0], buffer, sizeof(buffer))) > 0) {
            output.append(buffer, static_cast<size_t>(read));
        }
        close(pipe_handles[0]);
        int status = 0;
        waitpid(child, &status, 0);
        ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
        if (!ok) error = "system bridge exited unsuccessfully";
    }
#endif
    std::error_code cleanup_error;
    std::filesystem::remove_all(work_dir, cleanup_error);
    return ok;
}

uint32_t host_platform() {
#if defined(__APPLE__)
    return KYLIN_OCR_PLATFORM_MACOS;
#elif defined(_WIN32)
    return KYLIN_OCR_PLATFORM_WINDOWS;
#elif defined(__ANDROID__)
    return KYLIN_OCR_PLATFORM_ANDROID;
#elif defined(__OHOS__) || defined(OHOS_PLATFORM)
    return KYLIN_OCR_PLATFORM_OHOS;
#else
    return KYLIN_OCR_PLATFORM_LINUX;
#endif
}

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
int local_create_v6_tier(const char* tier, void*, const KylinOcrPolicy*,
                         void** out_state) {
    if (!out_state) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const std::string root = model_root();
    std::string det = (std::filesystem::path(root) / "v6" / tier / "det.onnx").string();
    std::string rec = (std::filesystem::path(root) / "v6" / tier / "rec.onnx").string();
    std::string dict = (std::filesystem::path(root) / "v6" / tier / "ppocr_keys_v6.txt").string();
    KylinOcr* handle = kylin_ocr_create(det.c_str(), rec.c_str(), dict.c_str());
    if (!handle) return KYLIN_OCR_ERR_IO;
    LocalState* state = new LocalState{handle};
    *out_state = state;
    return KYLIN_OCR_OK;
}

int local_create_v6_tiny(void* ctx, const KylinOcrPolicy* policy, void** out_state) {
    return local_create_v6_tier("tiny", ctx, policy, out_state);
}

int local_create_v6_small(void* ctx, const KylinOcrPolicy* policy, void** out_state) {
    return local_create_v6_tier("small", ctx, policy, out_state);
}

int local_create_v6_medium(void* ctx, const KylinOcrPolicy* policy, void** out_state) {
    return local_create_v6_tier("medium", ctx, policy, out_state);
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

KylinOcrProviderVtable local_v6_vtable(
    int (*create)(void*, const KylinOcrPolicy*, void**)) {
    KylinOcrProviderVtable vtable = local_vtable();
    vtable.create = create;
    return vtable;
}

const char* const k_generic_system_env = "KYLIN_SYSTEM_OCR_CMD";

struct SystemSpec {
    const char* id;
    const char* environment_variable;
    uint32_t platform;
    const char* native_source;
};

const SystemSpec k_system_specs[] = {
    {"system/apple-vision", "KYLIN_SYSTEM_APPLE_VISION_CMD",
     KYLIN_OCR_PLATFORM_IOS | KYLIN_OCR_PLATFORM_MACOS,
     "core/native/{ios,macos}/KylinOcrCore.swift"},
    {"system/android-auto", "KYLIN_SYSTEM_ANDROID_AUTO_CMD",
     KYLIN_OCR_PLATFORM_ANDROID,
     "core/native/android/src/main/kotlin/tech/kylinlab/kylin/ocr/KylinOcrCore.kt"},
    {"system/windows-auto", "KYLIN_SYSTEM_WINDOWS_AUTO_CMD",
     KYLIN_OCR_PLATFORM_WINDOWS, "core/native/windows/KylinOcrCore.cs"},
    {"system/ohos-core-vision", "KYLIN_SYSTEM_OHOS_CORE_VISION_CMD",
     KYLIN_OCR_PLATFORM_OHOS,
     "core/native/ohos/src/main/ets/KylinOcrCore.ets"},
};

std::string system_bridge_command(const SystemSpec& spec, uint32_t host) {
    const char* configured = std::getenv(spec.environment_variable);
    if (configured && *configured) return configured;
    if (host != 0 && (host & spec.platform) && !(host & ~spec.platform)) {
        configured = std::getenv(k_generic_system_env);
        if (configured && *configured) return configured;
    }
    return {};
}

struct SystemState {
    std::string id;
    std::string command;
    std::string last_error;
};

int system_create(void* user_data, const KylinOcrPolicy*, void** out_state) {
    if (!out_state || !user_data) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const SystemSpec* spec = static_cast<const SystemSpec*>(user_data);
    const std::string command = system_bridge_command(*spec, host_platform());
    if (command.empty()) return KYLIN_OCR_ERR_UNAVAILABLE;
    *out_state = new SystemState{spec->id, command, {}};
    kylin::log_info("facade.system", "bridge create",
                    {{"step", "system.create"}, {"action", "exit"},
                     {"result", "success"}, {"descriptor", spec->id},
                     {"bridge_source", spec->environment_variable}});
    return KYLIN_OCR_OK;
}

int system_recognize(void* opaque, const uint8_t* rgb, int width, int height,
                     const KylinOcrRecognizeOptions*, KylinOcrBlock* out_blocks,
                     int max_blocks, int* out_count, KylinOcrSummary* out_summary) {
    const auto started = std::chrono::steady_clock::now();
    if (!out_count) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    *out_count = 0;
    if (out_summary) std::memset(out_summary, 0, sizeof(*out_summary));
    SystemState* state = static_cast<SystemState*>(opaque);
    if (!state || !rgb || width <= 0 || height <= 0) return KYLIN_OCR_ERR_INVALID_ARGUMENT;

    const std::vector<uint8_t> png = encode_rgb_png(rgb, width, height);
    if (png.empty()) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    std::string output;
    std::string error;
    if (!run_system_bridge(state->command, png, output, error)) {
        state->last_error = error;
        kylin::log_error("facade.system", "bridge recognize failed",
                         {{"step", "system.recognize"}, {"action", "error"},
                          {"result", "failed"}, {"descriptor", state->id}});
        return KYLIN_OCR_ERR_INTERNAL;
    }
    const std::vector<std::string> texts = bridge_text_blocks(output);
    if (max_blocks > 0 && static_cast<int>(texts.size()) > max_blocks) {
        *out_count = static_cast<int>(texts.size());
        state->last_error = "system bridge returned more blocks than the caller allocated";
        return KYLIN_OCR_ERR_BUFFER_TOO_SMALL;
    }
    if (out_blocks) {
        for (size_t i = 0; i < texts.size(); ++i) {
            KylinOcrBlock& block = out_blocks[i];
            std::memset(&block, 0, sizeof(block));
            const size_t length = std::min<size_t>(texts[i].size(), 1023);
            std::memcpy(block.text, texts[i].data(), length);
            block.text_len = static_cast<int>(length);
        }
    }
    *out_count = static_cast<int>(texts.size());
    const int duration_ms = static_cast<int>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started).count());
    kylin::log_info("facade.system", "bridge recognize",
                    {{"step", "system.recognize"}, {"action", "exit"},
                     {"result", "success"}, {"descriptor", state->id},
                     {"blocks", std::to_string(texts.size())},
                     {"duration_ms", std::to_string(duration_ms)}});
    return KYLIN_OCR_OK;
}

void system_destroy(void* opaque) {
    delete static_cast<SystemState*>(opaque);
}

const char* system_last_error(void* opaque) {
    SystemState* state = static_cast<SystemState*>(opaque);
    return state ? state->last_error.c_str() : nullptr;
}

KylinOcrProviderVtable system_vtable() {
    KylinOcrProviderVtable vtable{};
    vtable.struct_size = sizeof(vtable);
    vtable.spi_version = KYLIN_OCR_PROVIDER_SPI_VERSION;
    vtable.create = system_create;
    vtable.recognize = system_recognize;
    vtable.destroy = system_destroy;
    vtable.last_error = system_last_error;
    return vtable;
}

#if defined(KYLIN_FACADE_WITH_CLOUD)
const char* const k_cloud_vendors[] = {"deepseek", "glm", "qwen"};

std::string default_credential_env(const std::string& vendor) {
    if (vendor == "deepseek") return "DEEPSEEK_API_KEY";
    if (vendor == "glm") return "GLM_API_KEY";
    return "DASHSCOPE_API_KEY";
}

void cloud_audit(const KylinCloudAuditEntry* entry, void*) {
    if (!entry) return;
    kylin::log_info("facade.cloud", "cloud upload audited",
                    {{"step", "cloud.audit"}, {"action", "exit"},
                     {"result", "success"},
                     {"provider", entry->provider ? entry->provider : "unknown"},
                     {"trace_id", entry->trace_id ? entry->trace_id : "no-trace"}});
}

void cloud_trace(const KylinCloudTraceEntry* entry, void*) {
    if (!entry) return;
    kylin::log_debug("facade.cloud", "cloud transport checkpoint",
                     {{"step", entry->step ? entry->step : "cloud"},
                      {"action", entry->action ? entry->action : "unknown"},
                      {"result", entry->result ? entry->result : "unknown"},
                      {"trace_id", entry->trace_id ? entry->trace_id : "no-trace"},
                      {"url", entry->url ? entry->url : ""},
                      {"duration_ms", std::to_string(entry->duration_ms)},
                      {"status_code", std::to_string(entry->status_code)}});
}

struct CloudState {
    KylinCloud* handle;
    std::string vendor;
    std::string source_path;
    std::string last_error;
};

int cloud_create(void* user_data, const KylinOcrPolicy*, void** out_state) {
    if (!out_state || !user_data) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    const std::string vendor = *static_cast<const char**>(user_data);
    const char* profile = std::getenv("KYLIN_OCR_CLOUD_PROFILE_JSON");
    const char* source = std::getenv("KYLIN_OCR_CLOUD_SOURCE_PATH");
    if (!profile || !*profile || !source || !*source) return KYLIN_OCR_ERR_UNAVAILABLE;
    const std::string configured_vendor = json_string_field(profile, "vendor");
    if (configured_vendor != vendor) {
        kylin::log_warn("facade.cloud", "profile vendor mismatch",
                        {{"step", "cloud.create"}, {"action", "error"},
                         {"result", "failed"}, {"descriptor", "cloud/" + vendor}});
        return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    }
    std::string credential_env = json_string_field(profile, "credentialEnvVar");
    if (credential_env.empty()) credential_env = default_credential_env(vendor);
    const char* credential = std::getenv(credential_env.c_str());
    if (!credential || !*credential) {
        // Credentials are resolved by name only; never read into a log or error.
        kylin::log_warn("facade.cloud", "credential not configured",
                        {{"step", "cloud.create"}, {"action", "error"},
                         {"result", "failed"}, {"descriptor", "cloud/" + vendor}});
        return KYLIN_OCR_ERR_AUTH;
    }
    KylinCloud* handle = kylin_cloud_create(profile, static_cast<int>(std::strlen(profile)));
    if (!handle) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    if (kylin_cloud_set_audit_sink(handle, cloud_audit, nullptr) != 0 ||
        kylin_cloud_set_trace_sink(handle, cloud_trace, nullptr) != 0) {
        kylin_cloud_destroy(handle);
        return KYLIN_OCR_ERR_INTERNAL;
    }
    *out_state = new CloudState{handle, vendor, source, {}};
    kylin::log_info("facade.cloud", "cloud provider create",
                    {{"step", "cloud.create"}, {"action", "exit"},
                     {"result", "success"}, {"descriptor", "cloud/" + vendor}});
    return KYLIN_OCR_OK;
}

int cloud_error_code(const std::string& message) {
    if (message.find("credential") != std::string::npos) return KYLIN_OCR_ERR_AUTH;
    if (message.find("allow") != std::string::npos) return KYLIN_OCR_ERR_POLICY_DENIED;
    if (message.find("limit") != std::string::npos) return KYLIN_OCR_ERR_LIMIT_EXCEEDED;
    return KYLIN_OCR_ERR_NETWORK;
}

int cloud_recognize(void* opaque, const uint8_t* rgb, int width, int height,
                    const KylinOcrRecognizeOptions*, KylinOcrBlock* out_blocks,
                    int max_blocks, int* out_count, KylinOcrSummary* out_summary) {
    const auto started = std::chrono::steady_clock::now();
    if (!out_count) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    *out_count = 0;
    if (out_summary) std::memset(out_summary, 0, sizeof(*out_summary));
    CloudState* state = static_cast<CloudState*>(opaque);
    if (!state || !rgb || width <= 0 || height <= 0) return KYLIN_OCR_ERR_INVALID_ARGUMENT;

    const std::vector<uint8_t> png = encode_rgb_png(rgb, width, height);
    if (png.empty()) return KYLIN_OCR_ERR_INVALID_ARGUMENT;
    std::vector<KylinCloudBlock> bridge_blocks(256);
    KylinCloudUsage usage{-1, -1, -1};
    int cloud_count = 0;
    if (kylin_cloud_recognize(state->handle, png.data(),
            static_cast<int>(png.size()), "image/png", 9,
            state->source_path.c_str(), static_cast<int>(state->source_path.size()),
            0, bridge_blocks.data(), static_cast<int>(bridge_blocks.size()),
            &cloud_count, &usage) != 0) {
        state->last_error = kylin_cloud_last_error_message();
        kylin::log_error("facade.cloud", "cloud recognize failed",
                         {{"step", "cloud.recognize"}, {"action", "error"},
                          {"result", "failed"}, {"descriptor", "cloud/" + state->vendor}});
        return cloud_error_code(state->last_error);
    }
    if (cloud_count < 0 || cloud_count > static_cast<int>(bridge_blocks.size())) {
        state->last_error = "cloud provider returned an invalid block count";
        return KYLIN_OCR_ERR_INTERNAL;
    }
    if (!out_blocks || max_blocks < cloud_count) {
        *out_count = cloud_count;
        state->last_error = "cloud result needs more blocks than the caller allocated";
        return cloud_count == 0 ? KYLIN_OCR_OK : KYLIN_OCR_ERR_BUFFER_TOO_SMALL;
    }
    for (int i = 0; i < cloud_count; ++i) {
        KylinOcrBlock& block = out_blocks[i];
        const KylinCloudBlock& source = bridge_blocks[static_cast<size_t>(i)];
        std::memset(&block, 0, sizeof(block));
        const size_t length = std::min<size_t>(source.text_len > 0 ? source.text_len : 0, 1023);
        std::memcpy(block.text, source.text, length);
        block.text_len = static_cast<int>(length);
    }
    *out_count = cloud_count;
    if (out_summary && usage.total_tokens >= 0) {
        out_summary->fields |= KYLIN_OCR_SUMMARY_FIELD_USAGE;
        out_summary->usage_tokens = usage.total_tokens;
    }
    const int duration_ms = static_cast<int>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started).count());
    kylin::log_info("facade.cloud", "cloud recognize",
                    {{"step", "cloud.recognize"}, {"action", "exit"},
                     {"result", "success"}, {"descriptor", "cloud/" + state->vendor},
                     {"blocks", std::to_string(cloud_count)},
                     {"duration_ms", std::to_string(duration_ms)}});
    return KYLIN_OCR_OK;
}

void cloud_destroy(void* opaque) {
    CloudState* state = static_cast<CloudState*>(opaque);
    if (!state) return;
    kylin_cloud_destroy(state->handle);
    delete state;
}

const char* cloud_last_error(void* opaque) {
    CloudState* state = static_cast<CloudState*>(opaque);
    if (state && !state->last_error.empty()) return state->last_error.c_str();
    return kylin_cloud_last_error_message();
}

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

void register_builtin(KylinOcrDescriptor descriptor, KylinOcrProviderVtable vtable,
                      void* user_data = nullptr) {
    ProviderEntry entry{};
    entry.descriptor = descriptor;
    entry.vtable = vtable;
    entry.user_data = user_data;
    entry.provider_registered = false;
    g_registry.push_back(entry);
}

void initialize_registry() {
    if (g_initialized) return;
    std::lock_guard<std::mutex> lock(g_registry_mutex);
    if (g_initialized) return;
    // The unified logger's log_emit() cannot lazily call log_init() while it
    // holds its own mutex, so initialize it once before any provider logs.
    kylin::log_init("kylin-ocr-facade");
    const std::string root = model_root();
    const bool v4_ready = all_exist(root, "det/ch_PP-OCRv4_det_infer.onnx") &&
                          all_exist(root, "rec/ch_PP-OCRv4_rec_infer.onnx") &&
                          all_exist(root, "rec/ppocr_keys_v1.txt");
    const bool v6_tiny_ready = all_exist(root, "v6/tiny/det.onnx") &&
                               all_exist(root, "v6/tiny/rec.onnx") &&
                               all_exist(root, "v6/tiny/ppocr_keys_v6.txt");
    const bool v6_small_ready = all_exist(root, "v6/small/det.onnx") &&
                                all_exist(root, "v6/small/rec.onnx") &&
                                all_exist(root, "v6/small/ppocr_keys_v6.txt");
    const bool v6_medium_ready = all_exist(root, "v6/medium/det.onnx") &&
                                 all_exist(root, "v6/medium/rec.onnx") &&
                                 all_exist(root, "v6/medium/ppocr_keys_v6.txt");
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
    if (v6_tiny_ready) tiny.available = 1;
    else set_unavailable(tiny, "pinned PP-OCRv6 tiny assets not provisioned");
    // Every tier carries its own create; an unavailable tier cannot fall back
    // to another tier even if availability changes after catalog population.
    register_builtin(tiny, local_v6_vtable(local_create_v6_tiny));

    KylinOcrDescriptor v6_small = make_descriptor("localAi/ppocr-v6-small", "localAi",
        "PP-OCRv6 small on-device", desktop, "pp-ocr-v6");
    if (v6_small_ready) v6_small.available = 1;
    else set_unavailable(v6_small, "pinned PP-OCRv6 small assets not provisioned");
    register_builtin(v6_small, local_v6_vtable(local_create_v6_small));

    KylinOcrDescriptor medium = make_descriptor("localAi/ppocr-v6-medium", "localAi",
        "PP-OCRv6 medium on-device", desktop, "pp-ocr-v6");
    if (v6_medium_ready) medium.available = 1;
    else set_unavailable(medium, "pinned PP-OCRv6 medium assets not provisioned");
    register_builtin(medium, local_v6_vtable(local_create_v6_medium));

    const char* system_names[] = {"Apple Vision", "Android auto OCR",
                                  "Windows auto OCR", "HarmonyOS Core Vision"};
    const uint32_t host = host_platform();
    for (int i = 0; i < 4; ++i) {
        const SystemSpec& spec = k_system_specs[i];
        KylinOcrDescriptor descriptor = make_descriptor(spec.id, "system",
            system_names[i], spec.platform, "");
        descriptor.capabilities.is_offline = 1;
        descriptor.capabilities.has_bbox = 1;
        descriptor.capabilities.has_confidence = (i == 0) ? 1 : 0;
        descriptor.capabilities.orientation_modes = (i == 0 || i == 3)
            ? (KYLIN_OCR_ORIENT_90 | KYLIN_OCR_ORIENT_180 | KYLIN_OCR_ORIENT_270)
            : KYLIN_OCR_ORIENT_180;
        const std::string command = system_bridge_command(spec, host);
        if (!(spec.platform & host)) {
            set_unavailable(descriptor, "no native system OCR implementation on this host");
        } else if (command.empty()) {
            const std::string reason = std::string("system bridge not configured; set ") +
                                       spec.environment_variable;
            set_unavailable(descriptor, reason.c_str());
        } else {
            descriptor.available = 1;
        }
        register_builtin(descriptor, system_vtable(),
                         const_cast<void*>(static_cast<const void*>(&spec)));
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
#if defined(KYLIN_FACADE_WITH_CLOUD)
        descriptor.available = 1;
        void* vendor = const_cast<void*>(static_cast<const void*>(&k_cloud_vendors[i]));
        register_builtin(descriptor, cloud_vtable(), vendor);
#else
        set_unavailable(descriptor, "libkylin_cloud not built; no TLS backend");
        register_builtin(descriptor, KylinOcrProviderVtable{});
#endif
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
    // A platform bridge may take over a builtin system descriptor once; the
    // builtin bridge is a default, not an SPI registration. Any second SPI
    // registration (and every localAi/cloud builtin) remains a duplicate.
    const bool replaceable_builtin_system = !entry->provider_registered &&
        std::strcmp(entry->descriptor.type, "system") == 0;
    if (entry->provider_registered ||
        (entry->vtable.create != nullptr && !replaceable_builtin_system)) {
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
