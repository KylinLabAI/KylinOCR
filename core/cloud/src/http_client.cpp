#include "http_client.hpp"

#include <mutex>

#ifdef KYLIN_CLOUD_WITH_CURL
#include <curl/curl.h>
#endif

#if defined(KYLIN_CLOUD_WITH_WINHTTP)
#include <windows.h>
#include <winhttp.h>
#include <locale>
#include <codecvt>
#endif

namespace kylin_cloud_detail {

namespace {

#ifdef KYLIN_CLOUD_WITH_CURL

std::once_flag curl_init_flag;

void ensure_curl_init() {
    std::call_once(curl_init_flag, []() { curl_global_init(CURL_GLOBAL_DEFAULT); });
}

size_t write_body(char* data, size_t size, size_t count, void* userdata) {
    auto* body = static_cast<std::string*>(userdata);
    body->append(data, size * count);
    return size * count;
}

curl_slist* build_headers(const HttpRequest& request) {
    curl_slist* headers = nullptr;
    for (const auto& header : request.headers) {
        // CURL accepts "Name: value"; values are never echoed by this module.
        headers = curl_slist_append(headers,
                                    (header.first + ": " + header.second).c_str());
    }
    headers = curl_slist_append(headers, "Accept: application/json");
    headers = curl_slist_append(headers, "Expect:");
    headers = curl_slist_append(
        headers, ("X-Trace-Id: " + request.trace_id).c_str());
    return headers;
}

#endif

#if defined(KYLIN_CLOUD_WITH_WINHTTP)

std::wstring to_wide(const std::string& value) {
    if (value.empty()) return std::wstring();
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, value.data(), static_cast<int>(value.size()), nullptr, 0);
    std::wstring result(static_cast<size_t>(length), L'\0');
    if (length > 0) {
        MultiByteToWideChar(CP_UTF8, 0, value.data(),
                            static_cast<int>(value.size()), result.data(), length);
    }
    return result;
}

bool split_url(const std::string& url, std::wstring& host, INTERNET_PORT& port,
               std::wstring& path, bool& secure, std::string& error) {
    const size_t scheme_end = url.find("://");
    if (scheme_end == std::string::npos) {
        error = "cloud endpoint must include an http(s) scheme";
        return false;
    }
    const std::string scheme = url.substr(0, scheme_end);
    secure = scheme == "https";
    if (!secure && scheme != "http") {
        error = "cloud endpoint scheme must be http or https";
        return false;
    }
    size_t authority_start = scheme_end + 3;
    size_t authority_end = url.find('/', authority_start);
    if (authority_end == std::string::npos) authority_end = url.size();
    std::string authority = url.substr(authority_start, authority_end - authority_start);
    const size_t colon = authority.rfind(':');
    if (colon != std::string::npos) {
        const std::string port_text = authority.substr(colon + 1);
        if (port_text.empty() || port_text.size() > 5) {
            error = "cloud endpoint port must be in 1..65535";
            return false;
        }
        unsigned int parsed_port = 0;
        for (char c : port_text) {
            if (c < '0' || c > '9') {
                error = "cloud endpoint port must be numeric";
                return false;
            }
            parsed_port = parsed_port * 10u + static_cast<unsigned int>(c - '0');
        }
        if (parsed_port == 0 || parsed_port > 65535u) {
            error = "cloud endpoint port must be in 1..65535";
            return false;
        }
        port = static_cast<INTERNET_PORT>(parsed_port);
        authority = authority.substr(0, colon);
    } else {
        port = secure ? INTERNET_DEFAULT_HTTPS_PORT : INTERNET_DEFAULT_HTTP_PORT;
    }
    if (authority.empty()) {
        error = "cloud endpoint has no host";
        return false;
    }
    host = to_wide(authority);
    path = to_wide(authority_end < url.size() ? url.substr(authority_end) : "/");
    return true;
}

std::string winhttp_error(DWORD code) {
    return "HTTPS transport failed (WinHTTP error " + std::to_string(code) + ")";
}

bool http_post_winhttp(const HttpRequest& request, HttpResponse& response,
                       std::string& error) {
    std::wstring host;
    std::wstring path;
    INTERNET_PORT port = 0;
    bool secure = false;
    if (!split_url(request.url, host, port, path, secure, error)) return false;

    HINTERNET session = WinHttpOpen(L"KylinOCR-Core-Cloud/1",
        WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_NO_PROXY_NAME,
        WINHTTP_NO_PROXY_BYPASS, 0);
    if (session == nullptr) {
        error = winhttp_error(GetLastError());
        return false;
    }
    HINTERNET connection = WinHttpConnect(session, host.c_str(), port, 0);
    if (connection == nullptr) {
        error = winhttp_error(GetLastError());
        WinHttpCloseHandle(session);
        return false;
    }
    HINTERNET handle = WinHttpOpenRequest(connection, L"POST", path.c_str(),
        nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
        secure ? WINHTTP_FLAG_SECURE : 0);
    if (handle == nullptr) {
        error = winhttp_error(GetLastError());
        WinHttpCloseHandle(connection);
        WinHttpCloseHandle(session);
        return false;
    }

    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    if (!WinHttpSetOption(handle, WINHTTP_OPTION_REDIRECT_POLICY, &redirect,
                          sizeof(redirect))) {
        error = winhttp_error(GetLastError());
        WinHttpCloseHandle(handle);
        WinHttpCloseHandle(connection);
        WinHttpCloseHandle(session);
        return false;
    }
    WinHttpSetTimeouts(handle, 30000, 30000,
                       request.timeout_seconds * 1000,
                       request.timeout_seconds * 1000);
    for (const auto& header : request.headers) {
        const std::wstring wide = to_wide(header.first + ": " + header.second);
        WinHttpAddRequestHeaders(handle, wide.c_str(),
                                 static_cast<DWORD>(wide.size()),
                                 WINHTTP_ADDREQ_FLAG_ADD_IF_NEW);
    }
    WinHttpAddRequestHeaders(handle, L"Accept: application/json",
                             static_cast<DWORD>(wcslen(L"Accept: application/json")),
                             WINHTTP_ADDREQ_FLAG_ADD_IF_NEW);
    const std::wstring trace_header =
        to_wide("X-Trace-Id: " + request.trace_id);
    WinHttpAddRequestHeaders(handle, trace_header.c_str(),
                             static_cast<DWORD>(trace_header.size()),
                             WINHTTP_ADDREQ_FLAG_ADD_IF_NEW);

    const DWORD body_size = static_cast<DWORD>(request.body.size());
    BOOL sent = WinHttpSendRequest(handle, WINHTTP_NO_ADDITIONAL_HEADERS, 0,
        body_size ? const_cast<char*>(request.body.data()) : nullptr,
        body_size, body_size, 0);
    if (sent && !WinHttpReceiveResponse(handle, nullptr)) sent = FALSE;
    if (!sent) {
        error = winhttp_error(GetLastError());
    } else {
        DWORD status = 0;
        DWORD status_size = sizeof(status);
        if (WinHttpQueryHeaders(handle,
                WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                WINHTTP_HEADER_NAME_BY_INDEX, &status, &status_size,
                WINHTTP_NO_HEADER_INDEX)) {
            response.status_code = status;
        }
        DWORD available = 0;
        while (WinHttpQueryDataAvailable(handle, &available) && available > 0) {
            std::string chunk(static_cast<size_t>(available), '\0');
            DWORD read = 0;
            if (!WinHttpReadData(handle, chunk.data(), available, &read)) {
                error = winhttp_error(GetLastError());
                break;
            }
            response.body.append(chunk.data(), static_cast<size_t>(read));
        }
    }

    WinHttpCloseHandle(handle);
    WinHttpCloseHandle(connection);
    WinHttpCloseHandle(session);
    return error.empty();
}

#endif

} // namespace

bool http_post(const HttpRequest& request, HttpResponse& response,
               std::string& error) {
#ifdef KYLIN_CLOUD_WITH_CURL
    ensure_curl_init();

    CURL* curl = curl_easy_init();
    if (curl == nullptr) {
        error = "cannot initialise HTTPS transport";
        return false;
    }

    curl_slist* headers = build_headers(request);
    curl_easy_setopt(curl, CURLOPT_URL, request.url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_POST, 1L);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, request.body.data());
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE_LARGE,
                     static_cast<curl_off_t>(request.body.size()));
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write_body);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &response.body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT,
                     static_cast<long>(request.timeout_seconds));
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 30L);
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    // Defaults (peer verification on, host check strict) are intentional.
    // Do not disable them: cloud OCR uploads sensitive images.
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "KylinOCR-Core-Cloud/1");

    const CURLcode code = curl_easy_perform(curl);
    if (code != CURLE_OK) {
        // curl_easy_strerror does not include headers or payload.
        error = std::string("HTTPS transport failed: ") + curl_easy_strerror(code);
    } else {
        curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &response.status_code);
    }

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);
    return error.empty();
#elif defined(KYLIN_CLOUD_WITH_WINHTTP)
    return http_post_winhttp(request, response, error);
#else
    (void)request;
    (void)response;
    error = ("cloud OCR needs libkylin_cloud built with a CURL/TLS backend; "
             "this core slice has no HTTPS transport");
    return false;
#endif
}

} // namespace kylin_cloud_detail
