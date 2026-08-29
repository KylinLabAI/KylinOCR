// Path adapter for the ONNX Runtime C++ API.
//
// On Windows the prebuilt ONNX Runtime defines ORTCHAR_T as wchar_t, so
// Ort::Session(Env&, const ORTCHAR_T*, ...) expects a wide string. Passing a
// narrow `const char*` matches no constructor and MSVC reports the misleading
//   error C2440: '<function-style-cast>': cannot convert from
//   'initializer list' to 'Ort::Session'
// On Linux/macOS ORTCHAR_T is char and the path passes through unchanged.
//
// Usage:
//   auto ort_path = kylin_to_ort_path(model_path);
//   session = Ort::Session(env, ort_path.c_str(), opts);
#pragma once

#include <string>

#ifdef _WIN32

#include <cstring>

namespace kylin {
/// Narrow -> wide conversion for ORTCHAR_T (wchar_t) APIs on Windows.
/// Only safe for ASCII/paths without non-ASCII characters; model paths are
/// ASCII in this project.
inline std::wstring kylin_to_ort_path(const char* path) {
  std::wstring wide;
  if (!path) return wide;
  const std::size_t n = std::strlen(path);
  wide.reserve(n);
  for (std::size_t i = 0; i < n; ++i) {
    wide.push_back(static_cast<wchar_t>(static_cast<unsigned char>(path[i])));
  }
  return wide;
}
}  // namespace kylin

#else

namespace kylin {
/// No-op on POSIX — ORTCHAR_T is char.
inline std::string kylin_to_ort_path(const char* path) {
  return path ? std::string(path) : std::string();
}
}  // namespace kylin

#endif
