#include "http_client.hpp"

#include <mutex>

#ifdef KYLIN_CLOUD_WITH_CURL
#include <curl/curl.h>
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
#else
    (void)request;
    (void)response;
    error = ("cloud OCR needs libkylin_cloud built with a CURL/TLS backend; "
             "this core slice has no HTTPS transport");
    return false;
#endif
}

} // namespace kylin_cloud_detail
