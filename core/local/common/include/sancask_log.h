// SanCask unified local-file logger (C++ OCR engine).
//
// Implements the cross-language contract from skills/logger-architect:
// L0 local rotating JSON file (default, mandatory), envelope fields,
// 32-hex trace_id, PII-safe device_id, sink-level redaction.
//
// Header-only-ish: declare in this header, define in sancask_log.cpp.
// Preferred SDK: spdlog (backup: glog). This minimal implementation uses the
// C++ standard library only so it can be linked into the engine without
// adding a third-party dependency to the build.

#ifndef SANCASK_LOG_H
#define SANCASK_LOG_H

#include <string>
#include <string_view>
#include <map>
#include <functional>

namespace sancask {

enum class LogLevel { TRACE, DEBUG, INFO, WARN, ERROR, FATAL };

// Initialize the logger: opens the rotating JSON file at
// ~/.sancask/logs/<service>-YYYY-MM-DD.log (10 MB rotation, keep 20).
// Call once at engine startup. device_id is sha256(hostname)[:16],
// persisted in the logs dir.
void log_init(std::string_view service = "sancask-ocr-engine");

// Generate a 32-hex trace_id (W3C traceparent format).
std::string new_trace_id();

// Generate/load the persisted device_id.
std::string device_id();

// Set the active trace_id for the current thread (thread-local).
void set_trace_id(std::string_view tid);
std::string get_trace_id();

// Emit a log record with the unified envelope. `fields` is a flat map of
// string keys -> JSON-ish string values (already serialized by caller).
void log_emit(LogLevel level, std::string_view component,
              std::string_view message,
              const std::map<std::string, std::string>& fields = {});

// Convenience helpers.
void log_trace(std::string_view component, std::string_view msg,
               const std::map<std::string, std::string>& f = {});
void log_debug(std::string_view component, std::string_view msg,
               const std::map<std::string, std::string>& f = {});
void log_info(std::string_view component, std::string_view msg,
              const std::map<std::string, std::string>& f = {});
void log_warn(std::string_view component, std::string_view msg,
              const std::map<std::string, std::string>& f = {});
void log_error(std::string_view component, std::string_view msg,
               const std::map<std::string, std::string>& f = {});
void log_fatal(std::string_view component, std::string_view msg,
               const std::map<std::string, std::string>& f = {});

}  // namespace sancask

#endif  // SANCASK_LOG_H
