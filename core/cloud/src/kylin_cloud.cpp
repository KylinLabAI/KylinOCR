#include "kylin_cloud.h"

#include "http_client.hpp"
#include "json.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <ctime>
#include <cstring>
#include <filesystem>
#include <iomanip>
#include <memory>
#include <mutex>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

// Complete the opaque C handle declared in kylin_cloud.h at global scope, so the
// extern "C" entry points below see one type instead of a same-named anonymous
// namespace struct.
enum class Vendor { DeepSeek, Glm, Qwen };
enum class AuthScheme { Bearer, RawKey };

struct KylinCloud {
    Vendor vendor = Vendor::DeepSeek;
    AuthScheme auth_scheme = AuthScheme::Bearer;
    std::string endpoint;
    std::string model;
    std::string credential_env_var;
    int min_pixels = 3072;
    int max_pixels = 8388608;
    bool allow_loopback_http = false;
    std::vector<std::string> allowed_paths;
    KylinCloudAuditSink audit_sink = nullptr;
    void* audit_user_data = nullptr;
    KylinCloudTraceSink trace_sink = nullptr;
    void* trace_user_data = nullptr;
};

namespace {

using kylin_cloud_detail::HttpRequest;
using kylin_cloud_detail::HttpResponse;
using kylin_cloud_detail::JsonParser;
using kylin_cloud_detail::JsonValue;
using kylin_cloud_detail::http_post;
using kylin_cloud_detail::quote;

thread_local std::string g_last_error;

void set_error(const std::string& message) {
    g_last_error = message;
    if (g_last_error.empty()) g_last_error = "unknown cloud error";
}

std::string trim(const std::string& value) {
    size_t first = 0;
    while (first < value.size() &&
           std::isspace(static_cast<unsigned char>(value[first]))) ++first;
    size_t last = value.size();
    while (last > first &&
           std::isspace(static_cast<unsigned char>(value[last - 1]))) --last;
    return value.substr(first, last - first);
}

std::string lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

std::vector<std::string> split_lines(const std::string& text) {
    std::vector<std::string> lines;
    std::istringstream stream(text);
    std::string line;
    while (std::getline(stream, line)) {
        line = trim(line);
        if (!line.empty()) lines.push_back(line);
    }
    return lines;
}

std::string trim_text(const std::string& text) {
    const size_t limit = 1023;
    std::string out = text.substr(0, limit);
    if (out.size() == limit) {
        // Back off to the last UTF-8 code-point boundary.
        while (!out.empty() &&
               (static_cast<unsigned char>(out.back()) & 0xC0) == 0x80) {
            out.pop_back();
        }
    }
    return out;
}

std::string base64_encode(const uint8_t* bytes, size_t length) {
    static const char* table =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((length + 2) / 3) * 4);
    for (size_t i = 0; i < length; i += 3) {
        const uint32_t chunk = static_cast<uint32_t>(bytes[i]) << 16 |
            (i + 1 < length ? static_cast<uint32_t>(bytes[i + 1]) << 8 : 0) |
            (i + 2 < length ? static_cast<uint32_t>(bytes[i + 2]) : 0);
        out.push_back(table[(chunk >> 18) & 0x3F]);
        out.push_back(table[(chunk >> 12) & 0x3F]);
        out.push_back(i + 1 < length ? table[(chunk >> 6) & 0x3F] : '=');
        out.push_back(i + 2 < length ? table[chunk & 0x3F] : '=');
    }
    return out;
}

std::string utc_timestamp() {
    const auto now = std::chrono::system_clock::now();
    const std::time_t seconds = std::chrono::system_clock::to_time_t(now);
    std::tm tm_value{};
#ifdef _WIN32
    gmtime_s(&tm_value, &seconds);
#else
    gmtime_r(&seconds, &tm_value);
#endif
    std::ostringstream out;
    out << std::put_time(&tm_value, "%Y-%m-%dT%H:%M:%SZ");
    return out.str();
}

std::string trace_id() {
    std::random_device device;
    std::mt19937 generator(device());
    std::uniform_int_distribution<int> byte(0, 255);
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (int i = 0; i < 16; ++i) out << std::setw(2) << byte(generator);
    return out.str();
}

bool loopback_host(const std::string& value) {
    const std::string prefix = "http://";
    if (value.compare(0, prefix.size(), prefix) != 0) return false;
    const size_t start = prefix.size();
    std::string host;
    if (value.compare(start, 5, "[::1]") == 0) {
        const size_t after = start + 5;
        if (after < value.size() && value[after] != ':' && value[after] != '/' &&
            value[after] != '?') {
            return false;
        }
        host = "::1";
    } else {
        const size_t end = value.find_first_of("/:?#", start);
        host = lower(value.substr(start, end == std::string::npos
                                            ? std::string::npos : end - start));
    }
    return host == "127.0.0.1" || host == "localhost" || host == "::1";
}

bool absolute_http_url(const std::string& value, bool allow_loopback_http = false) {
    const std::string scheme = lower(value.substr(0, value.find(':')));
    // Images and credentials must never leave the process over cleartext.
    // A recorded-response fixture can opt in to an explicit loopback HTTP
    // endpoint; production vendor endpoints must be HTTPS.
    return value.find('@') == std::string::npos &&
        value.find('#') == std::string::npos &&
        (scheme == "https" ||
         (scheme == "http" && allow_loopback_http && loopback_host(value))) &&
        value.size() > scheme.size() + 3;
}

std::string join_url(std::string base, const std::string& suffix) {
    while (!base.empty() && base.back() == '/') base.pop_back();
    if (base.size() >= suffix.size() &&
        base.compare(base.size() - suffix.size(), suffix.size(), suffix) == 0) {
        return base;
    }
    return base + suffix;
}

std::string data_url(const std::string& mime, const uint8_t* bytes, int length) {
    return "data:" + mime + ";base64," + base64_encode(bytes,
        static_cast<size_t>(length));
}

bool looks_secret_key(const std::string& key) {
    const std::string k = lower(key);
    return k.find("apikey") != std::string::npos ||
        k.find("api_key") != std::string::npos ||
        k.find("token") != std::string::npos ||
        k.find("secret") != std::string::npos ||
        k.find("password") != std::string::npos ||
        (k.find("credential") != std::string::npos && k != "credentialenvvar");
}

std::string canonical_path(const std::string& value, std::string& error) {
    std::error_code ec;
    const std::filesystem::path input(value);
    auto status = std::filesystem::symlink_status(input, ec);
    if (ec || status.type() == std::filesystem::file_type::not_found) {
        error = "path does not exist: " + value;
        return "";
    }
    if (status.type() == std::filesystem::file_type::symlink) {
        error = "symlinks are refused by the synthetic-fixture allow-list: " + value;
        return "";
    }
    const std::filesystem::path canonical = std::filesystem::canonical(input, ec);
    if (ec) {
        error = "cannot resolve path: " + value;
        return "";
    }
    return canonical.lexically_normal().generic_string();
}

bool image_dimensions(const uint8_t* bytes, int length, int& width, int& height) {
    if (length < 24 || bytes == nullptr) return false;
    if (bytes[0] == 0x89 && bytes[1] == 'P' && bytes[2] == 'N' && bytes[3] == 'G') {
        auto be32 = [&](int offset) -> uint32_t {
            return (static_cast<uint32_t>(bytes[offset]) << 24) |
                (static_cast<uint32_t>(bytes[offset + 1]) << 16) |
                (static_cast<uint32_t>(bytes[offset + 2]) << 8) |
                static_cast<uint32_t>(bytes[offset + 3]);
        };
        const uint32_t parsed_width = be32(16);
        const uint32_t parsed_height = be32(20);
        if (parsed_width > 2147483647U || parsed_height > 2147483647U) return false;
        width = static_cast<int>(parsed_width);
        height = static_cast<int>(parsed_height);
        return width > 0 && height > 0;
    }
    if (bytes[0] == 0xFF && bytes[1] == 0xD8) {
        size_t pos = 2;
        while (pos + 9 < static_cast<size_t>(length)) {
            if (bytes[pos] != 0xFF) { ++pos; continue; }
            const uint8_t marker = bytes[pos + 1];
            if (marker == 0xD8 || marker == 0xD9 || marker == 0x01 ||
                (marker >= 0xD0 && marker <= 0xD7)) {
                pos += 2;
                continue;
            }
            const size_t segment = (bytes[pos + 2] << 8) | bytes[pos + 3];
            if (segment < 2 || pos + 2 + segment > static_cast<size_t>(length)) return false;
            const bool sof = (marker >= 0xC0 && marker <= 0xC3) ||
                (marker >= 0xC5 && marker <= 0xC7) ||
                (marker >= 0xC9 && marker <= 0xCB) ||
                (marker >= 0xCD && marker <= 0xCF);
            if (sof) {
                height = (bytes[pos + 5] << 8) | bytes[pos + 6];
                width = (bytes[pos + 7] << 8) | bytes[pos + 8];
                return width > 0 && height > 0;
            }
            pos += 2 + segment;
        }
        return false;
    }
    if ((bytes[0] == 'G' && bytes[1] == 'I' && bytes[2] == 'F') && length >= 10) {
        width = bytes[6] | (bytes[7] << 8);
        height = bytes[8] | (bytes[9] << 8);
        return width > 0 && height > 0;
    }
    if (length >= 30 && std::memcmp(bytes + 8, "WEBP", 4) == 0 &&
        std::memcmp(bytes, "RIFF", 4) == 0) {
        if (std::memcmp(bytes + 12, "VP8X", 4) == 0) {
            width = 1 + (bytes[24] | (bytes[25] << 8) | (bytes[26] << 16));
            height = 1 + (bytes[27] | (bytes[28] << 8) | (bytes[29] << 16));
            return true;
        }
        if (std::memcmp(bytes + 12, "VP8 ", 4) == 0) {
            width = bytes[26] | (bytes[27] << 8);
            height = bytes[28] | (bytes[29] << 8);
            width &= 0x3FFF;
            height &= 0x3FFF;
            return width > 0 && height > 0;
        }
    }
    return false;
}

void collect_text_lines(const std::string& text, std::vector<std::string>& out) {
    auto lines = split_lines(text);
    out.insert(out.end(), lines.begin(), lines.end());
}

void collect_text(const JsonValue& value, std::vector<std::string>& out) {
    if (value.is_string()) {
        collect_text_lines(value.text, out);
        return;
    }
    if (value.is_array()) {
        for (const auto& item : value.array) collect_text(item, out);
        return;
    }
    if (value.is_object()) {
        if (const JsonValue* content = value.get("content")) collect_text(*content, out);
        else if (const JsonValue* text = value.get("text")) collect_text(*text, out);
    }
}

bool usage_from_json(const JsonValue& body, KylinCloudUsage& usage) {
    const JsonValue* value = body.get("usage");
    if (value == nullptr || !value->is_object()) return false;
    auto integer = [&](const char* key) -> long long {
        const JsonValue* field = value->get(key);
        if (field == nullptr || !field->is_number() ||
            !std::isfinite(field->number) || field->number < 0.0 ||
            field->number > 9.0e18) {
            return -1;
        }
        return static_cast<long long>(field->number);
    };
    usage.prompt_tokens = integer("prompt_tokens");
    usage.completion_tokens = integer("completion_tokens");
    usage.total_tokens = integer("total_tokens");
    return usage.prompt_tokens >= 0 || usage.completion_tokens >= 0 ||
        usage.total_tokens >= 0;
}

bool chat_response_text(const JsonValue& body, std::string& text,
                        std::string& error) {
    const JsonValue* choices = body.get("choices");
    if (choices == nullptr || !choices->is_array() || choices->array.empty()) {
        error = "vendor response has no choices[0]";
        return false;
    }
    const JsonValue* message = choices->array.front().get("message");
    if (message == nullptr) {
        error = "vendor response has no choices[0].message";
        return false;
    }
    const JsonValue* content = message->get("content");
    if (content == nullptr || !content->is_string() || content->text.empty()) {
        error = "vendor response has no text content";
        return false;
    }
    text = content->text;
    return true;
}

struct RequestPlan {
    HttpRequest http;
    std::vector<std::string> blocks;
};

bool build_deepseek(KylinCloud* profile, const uint8_t* bytes, int length,
                    const std::string& mime, RequestPlan& plan,
                    std::string& error) {
    if (length <= 0 || static_cast<size_t>(length) > 32ULL * 1024 * 1024) {
        error = "DeepSeek image exceeds the documented 32 MiB inline limit";
        return false;
    }
    const std::string normalized = lower(mime);
    if (normalized != "image/jpeg" && normalized != "image/png" &&
        normalized != "image/gif" && normalized != "image/webp") {
        error = "DeepSeek accepts JPEG, PNG, GIF or WebP only";
        return false;
    }
    int width = 0, height = 0;
    if (!image_dimensions(bytes, length, width, height)) {
        error = "DeepSeek input is not a decodable image header";
        return false;
    }
    if (width > 8192 || height > 8192) {
        error = "DeepSeek image exceeds the documented 8192 px side limit";
        return false;
    }

    const std::string image = data_url(mime, bytes, length);
    const std::string body =
        "{\"model\":" + quote(profile->model) +
        ",\"messages\":[{\"role\":\"user\",\"content\":[" +
        "{\"type\":\"text\",\"text\":\"Extract all visible text from this image. Return only the text.\"}," +
        "{\"type\":\"image_url\",\"image_url\":{\"url\":" + quote(image) + "}}]}]}";
    if (body.size() > 48ULL * 1024 * 1024) {
        error = "DeepSeek request exceeds the documented 48 MiB body limit";
        return false;
    }
    plan.http.url = join_url(profile->endpoint, "/chat/completions");
    plan.http.body = body;
    return true;
}

bool build_glm(KylinCloud* profile, const uint8_t* bytes, int length,
               const std::string& mime, int pdf_page_count, RequestPlan& plan,
               std::string& error) {
    const std::string normalized = lower(mime);
    if (normalized == "application/pdf") {
        if (static_cast<size_t>(length) > 50ULL * 1024 * 1024) {
            error = "GLM-OCR PDF exceeds the documented 50 MB limit";
            return false;
        }
        if (pdf_page_count <= 0 || pdf_page_count > 100) {
            error = "GLM-OCR requires a PDF page count in 1..100";
            return false;
        }
    } else {
        if (normalized != "image/jpeg" && normalized != "image/png") {
            error = "GLM-OCR accepts PDF, JPG or PNG only";
            return false;
        }
        if (static_cast<size_t>(length) > 10ULL * 1024 * 1024) {
            error = "GLM-OCR image exceeds the documented 10 MB limit";
            return false;
        }
    }
    plan.http.url = join_url(profile->endpoint, "/api/paas/v4/layout_parsing");
    plan.http.body = "{\"model\":" + quote(profile->model) + ",\"file\":" +
        quote(data_url(mime, bytes, length)) + "}";
    return true;
}

bool build_qwen(KylinCloud* profile, const uint8_t* bytes, int length,
                const std::string& mime, RequestPlan& plan, std::string& error) {
    if (!absolute_http_url(profile->endpoint, profile->allow_loopback_http)) {
        error = "Qwen OCR requires an HTTPS regional workspace endpoint";
        return false;
    }
    if (profile->min_pixels < 3072 || profile->max_pixels < profile->min_pixels ||
        profile->max_pixels > 30720000) {
        error = "Qwen min_pixels/max_pixels are outside the documented range";
        return false;
    }
    if (!mime.empty() && lower(mime) == "application/pdf") {
        error = "Qwen chat-completions OCR does not accept PDF input";
        return false;
    }
    const std::string image = data_url(mime, bytes, length);
    const std::string body =
        "{\"model\":" + quote(profile->model) +
        ",\"messages\":[{\"role\":\"user\",\"content\":[" +
        "{\"type\":\"text\",\"text\":\"Please output only the text content from the image without any additional descriptions or formatting.\"}," +
        "{\"type\":\"image_url\",\"image_url\":{\"url\":" + quote(image) + "}," +
        "\"min_pixels\":" + std::to_string(profile->min_pixels) +
        ",\"max_pixels\":" + std::to_string(profile->max_pixels) + "}]}]}";
    plan.http.url = join_url(profile->endpoint, "/chat/completions");
    plan.http.body = body;
    return true;
}

bool parse_vendor_response(Vendor vendor, const JsonValue& body,
                           std::vector<std::string>& blocks,
                           KylinCloudUsage& usage, std::string& error) {
    usage_from_json(body, usage);
    if (vendor == Vendor::Glm) {
        if (const JsonValue* details = body.get("layout_details")) {
            collect_text(*details, blocks);
        }
        if (blocks.empty()) {
            if (const JsonValue* markdown = body.get("md_results")) {
                collect_text(*markdown, blocks);
            }
        }
        if (blocks.empty()) {
            error = "GLM-OCR response has neither layout_details content nor md_results";
            return false;
        }
        return true;
    }

    std::string content;
    if (!chat_response_text(body, content, error)) return false;
    // Chat vendors may return a JSON array of text objects; accept it, but
    // otherwise treat each non-empty line as one canonical block.
    JsonValue structured;
    std::string ignored;
    if (JsonParser(content).parse(structured, ignored) && structured.is_array()) {
        collect_text(structured, blocks);
    }
    if (blocks.empty()) collect_text_lines(content, blocks);
    return !blocks.empty();
}

void emit_trace(KylinCloud* profile, const std::string& trace_id,
                const char* step, const char* action, const char* result,
                int duration_ms, const std::string& url, int status_code,
                const char* error_type) {
    if (profile == nullptr || profile->trace_sink == nullptr) return;
    KylinCloudTraceEntry entry{};
    entry.step = step;
    entry.action = action;
    entry.result = result;
    entry.trace_id = trace_id.c_str();
    entry.url = url.empty() ? nullptr : url.c_str();
    entry.error_type = error_type;
    entry.duration_ms = duration_ms;
    entry.status_code = status_code;
    profile->trace_sink(&entry, profile->trace_user_data);
}

} // namespace

extern "C" {

KylinCloud* kylin_cloud_create(const char* profile_json, int profile_json_len) {
    g_last_error.clear();
    if (profile_json == nullptr || profile_json_len <= 0) {
        set_error("profile JSON is empty");
        return nullptr;
    }
    JsonValue root;
    std::string parse_error;
    if (!JsonParser(std::string(profile_json,
            static_cast<size_t>(profile_json_len))).parse(root, parse_error)) {
        set_error(parse_error);
        return nullptr;
    }
    if (!root.is_object()) {
        set_error("profile JSON must be an object");
        return nullptr;
    }
    for (const auto& pair : root.object) {
        if (looks_secret_key(pair.first)) {
            set_error("profile JSON must not contain credentials: " + pair.first);
            return nullptr;
        }
    }

    auto profile = std::make_unique<KylinCloud>();
    const std::string vendor = lower(root.string_or("vendor", ""));
    if (vendor == "deepseek") profile->vendor = Vendor::DeepSeek;
    else if (vendor == "glm") profile->vendor = Vendor::Glm;
    else if (vendor == "qwen") profile->vendor = Vendor::Qwen;
    else {
        set_error("vendor must be deepseek, glm or qwen");
        return nullptr;
    }

    profile->endpoint = trim(root.string_or("endpoint", ""));
    if (profile->endpoint.empty()) {
        profile->endpoint = profile->vendor == Vendor::DeepSeek
            ? "https://api.deepseek.com"
            : (profile->vendor == Vendor::Glm ? "https://open.bigmodel.cn" : "");
    }
    const JsonValue* allow_http = root.get("allowLoopbackHttp");
    profile->allow_loopback_http = allow_http != nullptr && allow_http->is_bool() &&
        allow_http->boolean;
    if (!absolute_http_url(profile->endpoint, profile->allow_loopback_http)) {
        set_error("profile endpoint must be HTTPS; loopback HTTP requires "
                  "allowLoopbackHttp=true");
        return nullptr;
    }
    if (profile->endpoint.find('?') != std::string::npos) {
        set_error("profile endpoint must not contain a query string");
        return nullptr;
    }

    profile->model = trim(root.string_or("model", ""));
    const std::string default_model = profile->vendor == Vendor::DeepSeek
        ? "deepseek-flash" : (profile->vendor == Vendor::Glm ? "glm-ocr" : "qwen3.5-ocr");
    if (profile->model.empty()) profile->model = default_model;

    profile->credential_env_var = trim(root.string_or("credentialEnvVar", ""));
    const std::string default_env = profile->vendor == Vendor::DeepSeek
        ? "DEEPSEEK_API_KEY" : (profile->vendor == Vendor::Glm ? "GLM_API_KEY"
                                                               : "DASHSCOPE_API_KEY");
    if (profile->credential_env_var.empty()) profile->credential_env_var = default_env;
    if (profile->credential_env_var.find('=') != std::string::npos ||
        profile->credential_env_var.find(' ') != std::string::npos) {
        set_error("credentialEnvVar must be an environment variable name");
        return nullptr;
    }

    const std::string auth = lower(root.string_or("authScheme", "bearer"));
    if (auth == "raw" || auth == "rawkey" || auth == "raw_key") {
        profile->auth_scheme = AuthScheme::RawKey;
    } else if (auth == "bearer") {
        profile->auth_scheme = AuthScheme::Bearer;
    } else {
        set_error("authScheme must be bearer or raw");
        return nullptr;
    }
    if (profile->auth_scheme == AuthScheme::RawKey && profile->vendor != Vendor::Glm) {
        set_error("raw-key auth is only documented for GLM-OCR");
        return nullptr;
    }

    const JsonValue* min_pixels = root.get("minPixels");
    const JsonValue* max_pixels = root.get("maxPixels");
    profile->min_pixels = min_pixels && min_pixels->is_number()
        ? static_cast<int>(min_pixels->number) : 3072;
    profile->max_pixels = max_pixels && max_pixels->is_number()
        ? static_cast<int>(max_pixels->number) : 8388608;

    const JsonValue* allow_list = root.get("allowList");
    if (allow_list == nullptr || !allow_list->is_array() || allow_list->array.empty()) {
        set_error("allowList must contain at least one synthetic fixture path");
        return nullptr;
    }
    for (const auto& entry : allow_list->array) {
        if (!entry.is_string()) {
            set_error("allowList entries must be strings");
            return nullptr;
        }
        std::string reason;
        const std::string canonical = canonical_path(entry.text, reason);
        if (canonical.empty()) {
            set_error(reason);
            return nullptr;
        }
        profile->allowed_paths.push_back(canonical);
    }
    return profile.release();
}

int kylin_cloud_set_audit_sink(KylinCloud* handle, KylinCloudAuditSink sink,
                               void* user_data) {
    g_last_error.clear();
    if (handle == nullptr || sink == nullptr) {
        set_error("audit sink and handle are required");
        return -1;
    }
    handle->audit_sink = sink;
    handle->audit_user_data = user_data;
    return 0;
}

int kylin_cloud_set_trace_sink(KylinCloud* handle, KylinCloudTraceSink sink,
                               void* user_data) {
    g_last_error.clear();
    if (handle == nullptr) {
        set_error("trace sink needs a valid handle");
        return -1;
    }
    handle->trace_sink = sink;
    handle->trace_user_data = user_data;
    return 0;
}

int kylin_cloud_recognize(KylinCloud* handle,
                          const uint8_t* image_bytes, int image_len,
                          const char* mime, int mime_len,
                          const char* source_path, int source_path_len,
                          int pdf_page_count,
                          KylinCloudBlock* out_blocks, int max_blocks,
                          int* out_count, KylinCloudUsage* out_usage) {
    g_last_error.clear();
    if (out_count != nullptr) *out_count = 0;
    if (out_usage != nullptr) {
        out_usage->prompt_tokens = out_usage->completion_tokens =
            out_usage->total_tokens = -1;
    }
    const auto started = std::chrono::steady_clock::now();
    auto elapsed = [&]() {
        return static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started).count());
    };
    const std::string tid = trace_id();

    auto fail = [&](const std::string& reason) {
        set_error(reason);
        emit_trace(handle, tid, "cloud_recognize", "error", "failed", elapsed(),
                   "", -1, "core_error");
        return -1;
    };

    if (handle == nullptr || image_bytes == nullptr || image_len <= 0 ||
        mime == nullptr || mime_len <= 0 || source_path == nullptr ||
        source_path_len <= 0 || out_blocks == nullptr || max_blocks <= 0) {
        return fail("invalid cloud recognize arguments");
    }
    if (handle->audit_sink == nullptr) {
        return fail("audit sink is required before cloud recognition");
    }

    emit_trace(handle, tid, "cloud_recognize", "enter", "success", 0, "", -1, nullptr);

    const std::string path(source_path, static_cast<size_t>(source_path_len));
    std::string path_reason;
    const std::string canonical = canonical_path(path, path_reason);
    if (canonical.empty()) return fail(path_reason);
    if (std::find(handle->allowed_paths.begin(), handle->allowed_paths.end(),
                  canonical) == handle->allowed_paths.end()) {
        return fail("cloud upload blocked: source path is not an allow-listed synthetic fixture");
    }

    const char* env_value = std::getenv(handle->credential_env_var.c_str());
    const std::string credential = env_value == nullptr ? "" : trim(env_value);
    if (credential.empty()) {
        return fail("credential environment variable is not set: " +
                    handle->credential_env_var);
    }

    const std::string request_mime(mime, static_cast<size_t>(mime_len));
    RequestPlan plan;
    bool planned = false;
    std::string error;
    if (handle->vendor == Vendor::DeepSeek) {
        planned = build_deepseek(handle, image_bytes, image_len, request_mime, plan, error);
    } else if (handle->vendor == Vendor::Glm) {
        planned = build_glm(handle, image_bytes, image_len, request_mime,
                            pdf_page_count, plan, error);
    } else {
        planned = build_qwen(handle, image_bytes, image_len, request_mime, plan, error);
    }
    if (!planned) return fail(error);

    const std::string authorization = handle->auth_scheme == AuthScheme::RawKey
        ? credential : "Bearer " + credential;
    plan.http.headers.push_back({"Authorization", authorization});
    plan.http.headers.push_back({"Content-Type", "application/json"});
    plan.http.trace_id = tid;

    KylinCloudAuditEntry audit{};
    const std::string provider = handle->vendor == Vendor::DeepSeek
        ? "deepseek" : (handle->vendor == Vendor::Glm ? "glm" : "qwen");
    const std::string timestamp = utc_timestamp();
    audit.provider = provider.c_str();
    audit.timestamp = timestamp.c_str();
    audit.source_path = path.c_str();
    audit.trace_id = tid.c_str();
    // Validation passed: record the accepted upload immediately before egress.
    handle->audit_sink(&audit, handle->audit_user_data);

    HttpResponse response;
    if (!http_post(plan.http, response, error)) {
        emit_trace(handle, tid, "vendor_http", "error", "failed", elapsed(),
                   plan.http.url, -1, "transport_error");
        return fail(error);
    }
    emit_trace(handle, tid, "vendor_http", "exit",
               response.status_code == 200 ? "success" : "failed", elapsed(),
               plan.http.url, static_cast<int>(response.status_code), nullptr);
    if (response.status_code != 200) {
        // Never include the response body: it may contain image-derived text.
        return fail("vendor returned HTTP " + std::to_string(response.status_code));
    }

    JsonValue body;
    if (!JsonParser(response.body).parse(body, error) || !body.is_object()) {
        return fail("vendor response is not a JSON object");
    }
    std::vector<std::string> blocks;
    KylinCloudUsage usage{-1, -1, -1};
    if (!parse_vendor_response(handle->vendor, body, blocks, usage, error)) {
        return fail(error);
    }
    if (blocks.size() > static_cast<size_t>(max_blocks)) {
        return fail("cloud result needs more blocks than the caller allocated");
    }

    for (size_t i = 0; i < blocks.size(); ++i) {
        KylinCloudBlock& block = out_blocks[i];
        block = KylinCloudBlock{};
        block.bbox[0] = block.bbox[1] = block.bbox[2] = block.bbox[3] = 0.0F;
        block.confidence = 0.0F;
        block.has_bbox = 0;
        block.has_confidence = 0;
        const std::string text = trim_text(blocks[i]);
        std::memcpy(block.text, text.data(), text.size());
        block.text[text.size()] = '\0';
        block.text_len = static_cast<int>(text.size());
    }
    if (out_count != nullptr) *out_count = static_cast<int>(blocks.size());
    if (out_usage != nullptr) *out_usage = usage;
    emit_trace(handle, tid, "cloud_recognize", "exit", "success", elapsed(),
               "", 200, nullptr);
    return 0;
}

void kylin_cloud_destroy(KylinCloud* handle) { delete handle; }

const char* kylin_cloud_last_error_message(void) { return g_last_error.c_str(); }

int kylin_cloud_abi_version(void) { return 1; }

void kylin_cloud_reset_last_error(void) { g_last_error.clear(); }

} // extern "C"
