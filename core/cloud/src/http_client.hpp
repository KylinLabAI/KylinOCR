// http_client.hpp — private HTTPS transport for the core cloud module.
//
// A CURL development package is optional at build time. When it is absent the
// cloud target is not built at all; there is never a pure-C++ fallback that
// could silently send data over an insecure transport or reimplement vendor
// logic in a wrapper. The compiled-in error branch protects unusual builds
// where the source is compiled without the CMake definition.
#pragma once

#include <string>
#include <utility>
#include <vector>

namespace kylin_cloud_detail {

struct HttpRequest {
    std::string url;
    std::vector<std::pair<std::string, std::string>> headers;
    std::string body;
    std::string trace_id;
    int timeout_seconds = 300;
};

struct HttpResponse {
    long status_code = 0;
    std::string body;
};

/// Performs one POST. Credentials are supplied only in `headers` and are never
/// written to error strings or trace fields. Returns false with a non-empty
/// `error` on transport failure; an HTTP error status is a successful transport
/// and is reported through `response.status_code`.
bool http_post(const HttpRequest& request, HttpResponse& response,
               std::string& error);

} // namespace kylin_cloud_detail
