// Kylin unified local-file logger — C++ implementation.
// See kylin_log.h for the contract. Redaction is delegated to the KylinMask
// C++ SDK (the only external dependency of the C++ core — sanctioned, see
// AGENTS.md); the rest uses the standard library only.

#include "kylin_log.h"

#include <kylinmask.hpp>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fstream>
#include <mutex>
#include <random>
#include <sstream>
#include <thread>
#ifdef _WIN32
#include <direct.h>
#else
#include <sys/stat.h>
#include <sys/types.h>
#endif

#ifdef _WIN32
#include <windows.h>
// <windows.h> #defines ERROR as a macro (0), which breaks the qualified
// enumerator `LogLevel::ERROR`:
//   error C2589: 'constant': illegal token on right side of '::'
//   error C2062: type '<error>' unexpected
// This MUST come AFTER the <windows.h> include above — undefining earlier has
// no effect because windows.h re-defines it. LogLevel itself is unchanged;
// only the token clash is removed.
#undef ERROR
#else
#include <unistd.h>
#endif

namespace kylin {

namespace {

std::mutex g_mutex;
std::string g_service = "kylin-ocr-engine";
std::string g_log_path;
std::string g_device_id;
thread_local std::string g_trace_id = "no-trace";

const char* level_str(LogLevel l) {
  switch (l) {
    case LogLevel::TRACE: return "TRACE";
    case LogLevel::DEBUG: return "DEBUG";
    case LogLevel::INFO:  return "INFO";
    case LogLevel::WARN:  return "WARN";
    case LogLevel::ERROR: return "ERROR";
    case LogLevel::FATAL: return "FATAL";
  }
  return "INFO";
}

std::string home_dir() {
#ifdef _WIN32
  const char* u = std::getenv("USERPROFILE");
  return u ? u : ".";
#else
  const char* h = std::getenv("HOME");
  return h ? h : ".";
#endif
}

std::string hostname() {
  char buf[256] = {0};
#ifdef _WIN32
  DWORD n = sizeof(buf);
  GetComputerNameA(buf, &n);
#else
  gethostname(buf, sizeof(buf));
#endif
  return std::string(buf);
}

std::string sha256_hex(const std::string& in) {
  // Minimal SHA-256 (self-contained, no OpenSSL) for device_id only.
  // Standard FIPS 180-4 implementation.
  uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                   0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  uint32_t k[64] = {
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59c9c9c5,
      0x8f0ccc92, 0xabd9836e, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3,
      0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
      0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1,
      0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585,
      0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3,
      0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814,
      0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
  auto rotr = [](uint32_t x, uint32_t n) { return (x >> n) | (x << (32 - n)); };
  std::string msg = in;
  uint64_t bitlen = (uint64_t)msg.size() * 8;
  msg.push_back((char)0x80);
  while (msg.size() % 64 != 56) msg.push_back((char)0x00);
  for (int i = 7; i >= 0; --i)
    msg.push_back((char)((bitlen >> (i * 8)) & 0xff));
  for (size_t off = 0; off < msg.size(); off += 64) {
    uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
      w[i] = ((uint8_t)msg[off + i * 4] << 24) |
             ((uint8_t)msg[off + i * 4 + 1] << 16) |
             ((uint8_t)msg[off + i * 4 + 2] << 8) |
             ((uint8_t)msg[off + i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
      uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5],
             g = h[6], hh = h[7];
    for (int i = 0; i < 64; ++i) {
      uint32_t S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      uint32_t ch = (e & f) ^ ((~e) & g);
      uint32_t t1 = hh + S1 + ch + k[i] + w[i];
      uint32_t S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
      uint32_t t2 = S0 + maj;
      hh = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d;
    h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
  }
  std::ostringstream oss;
  for (int i = 0; i < 8; ++i) {
    oss << std::hex;
    oss.width(8); oss.fill('0');
    oss << h[i];
  }
  return oss.str();
}

std::string today() {
  std::time_t t = std::time(nullptr);
  std::tm tm{};
#ifdef _WIN32
  localtime_s(&tm, &t);
#else
  localtime_r(&t, &tm);
#endif
  char buf[16];
  std::strftime(buf, sizeof(buf), "%Y-%m-%d", &tm);
  return std::string(buf);
}

// Unified-logger redaction (contract §6.3) via the KylinMask C++ SDK.
// The deny-list is single-sourced from KylinMask's logger-v1 profile
// (KylinMask repo: configs/profiles/logger-v1.json) — the same 10 workspace
// keys, matched case-insensitively and recursively. This replaces the former
// local kRedactKeys/is_redact copy. If the profile changes upstream, update
// this literal (the redaction test pins the behavior).
kylinmask::Engine& mask_engine() {
  // logger-v1 profile as JSON: key-denylist redaction only, no content rules
  // (same scope the local implementation had).
  static const char* kLoggerV1Cfg =
      "{\"include_builtin\":false,"
      "\"structured\":{\"key_denylist\":[\"password\",\"token\","
      "\"authorization\",\"secret\",\"cookie\",\"ssn\",\"id_card\","
      "\"phone\",\"email\",\"api_key\"]}}";
  static kylinmask::Engine eng(kLoggerV1Cfg);
  return eng;
}

// Minimal JSON string escape.
std::string jstr(const std::string& s) {
  std::string o;
  o.reserve(s.size() + 2);
  o.push_back('"');
  for (char c : s) {
    switch (c) {
      case '"': o += "\\\""; break;
      case '\\': o += "\\\\"; break;
      case '\n': o += "\\n"; break;
      case '\r': o += "\\r"; break;
      case '\t': o += "\\t"; break;
      default: o.push_back(c);
    }
  }
  o.push_back('"');
  return o;
}

// Serialize `fields` to a JSON object string, run structured masking over it,
// and return the masked JSON (deny-listed key values replaced by "***").
// On any masking failure the fields are dropped entirely: a log record must
// never carry unmasked field values.
std::string masked_fields_json(const std::map<std::string, std::string>& fields) {
  std::ostringstream in;
  in << "{";
  bool first = true;
  for (const auto& kv : fields) {
    if (!first) in << ",";
    first = false;
    in << jstr(kv.first) << ":" << jstr(kv.second);
  }
  in << "}";
  try {
    return mask_engine().mask_json(in.str());
  } catch (const std::exception&) {
    return "{}";
  }
}

void rotate_if_needed(const std::string& path) {
  // crude size check; rotate keeps up to 20
  std::ifstream chk(path, std::ios::ate);
  if (!chk.is_open()) return;
  if (chk.tellg() <= 10 * 1024 * 1024) return;
  chk.close();
  for (int i = 19; i > 0; --i) {
    std::string old = path + "." + std::to_string(i);
    if (std::ifstream(old)) std::rename(old.c_str(), (path + "." + std::to_string(i + 1)).c_str());
  }
  if (std::ifstream(path)) std::rename(path.c_str(), (path + ".1").c_str());
}

}  // namespace

// NOTE: log_init MUST be called once at engine startup with the desired
// service name. If log_emit is called before log_init, it will fall back to
// log_init() with the default service ("kylin-ocr-engine") and that name
// cannot be changed afterwards (log_init always overwrites g_service).
void log_init(std::string_view service) {
  std::lock_guard<std::mutex> lk(g_mutex);
  g_service = std::string(service);
  std::string dir = home_dir() + "/.kylin/logs";
  // Also create the parent (~/.kylin). A single mkdir on the leaf fails with
  // ENOENT on a fresh home directory, which used to print a spurious
  // "cannot create log dir" warning on every engine create.
  const std::string parent = home_dir() + "/.kylin";
#ifdef _WIN32
  _mkdir(parent.c_str());
  int rc = _mkdir(dir.c_str());
#else
  mkdir(parent.c_str(), 0755);
  int rc = mkdir(dir.c_str(), 0755);
#endif
  // EEXIST (or already present) is fine; anything else means the log dir
  // could not be created and subsequent writes will silently fail.
  if (rc != 0 && errno != EEXIST) {
    std::fprintf(stderr,
                 "kylin-log: cannot create log dir '%s' (errno=%d)\n",
                 dir.c_str(), errno);
  }
  g_log_path = dir + "/" + g_service + "-" + today() + ".log";
  // device_id
  std::string idfile = dir + "/.device_id";
  std::ifstream f(idfile);
  if (f) {
    std::getline(f, g_device_id);
  } else {
    g_device_id = sha256_hex(hostname()).substr(0, 16);
    std::ofstream o(idfile);
    if (o) o << g_device_id;
  }
}

std::string new_trace_id() {
  static const char* hex = "0123456789abcdef";
  static thread_local std::random_device rd;
  static thread_local std::uniform_int_distribution<int> d(0, 15);
  std::string s;
  s.resize(32);
  for (int i = 0; i < 32; ++i) {
    s[i] = hex[d(rd)];
  }
  return s;
}

std::string device_id() {
  std::lock_guard<std::mutex> lk(g_mutex);
  if (g_device_id.empty()) {
    // Compute device_id without touching g_service: avoid implicit
    // log_init() re-entrancy that would reset the caller-set service name.
    g_device_id = sha256_hex(hostname()).substr(0, 16);
  }
  return g_device_id;
}

void set_trace_id(std::string_view tid) { g_trace_id = std::string(tid); }
std::string get_trace_id() { return g_trace_id.empty() ? "no-trace" : g_trace_id; }

void log_emit(LogLevel level, std::string_view component,
              std::string_view message,
              const std::map<std::string, std::string>& fields) {
  std::lock_guard<std::mutex> lk(g_mutex);
  if (g_log_path.empty()) log_init();

  std::time_t t = std::time(nullptr);
  std::tm tm{};
#ifdef _WIN32
  localtime_s(&tm, &t);
#else
  localtime_r(&t, &tm);
#endif
  char ts[32];
  std::strftime(ts, sizeof(ts), "%Y-%m-%dT%H:%M:%SZ", &tm);

  std::ostringstream oss;
  oss << "{\"timestamp\":\"" << ts << "\",\"level\":\"" << level_str(level)
      << "\",\"service\":\"" << g_service << "\",\"trace_id\":\""
      << get_trace_id() << "\",\"span_id\":null,\"device_id\":\""
      << g_device_id << "\",\"logger\":\"" << component
      << "\",\"message\":" << jstr(std::string(message))
      << ",\"fields\":" << masked_fields_json(fields) << "}\n";

  // Rotate BEFORE opening the output stream so writes always land on the
  // current (post-rotation) g_log_path, not a renamed .1 file.
  rotate_if_needed(g_log_path);
  std::ofstream out(g_log_path, std::ios::app);
  if (out) {
    out << oss.str();
  }
}

void log_trace(std::string_view c, std::string_view m,
               const std::map<std::string, std::string>& f) { log_emit(LogLevel::TRACE, c, m, f); }
void log_debug(std::string_view c, std::string_view m,
               const std::map<std::string, std::string>& f) { log_emit(LogLevel::DEBUG, c, m, f); }
void log_info(std::string_view c, std::string_view m,
              const std::map<std::string, std::string>& f) { log_emit(LogLevel::INFO, c, m, f); }
void log_warn(std::string_view c, std::string_view m,
              const std::map<std::string, std::string>& f) { log_emit(LogLevel::WARN, c, m, f); }
void log_error(std::string_view c, std::string_view m,
               const std::map<std::string, std::string>& f) { log_emit(LogLevel::ERROR, c, m, f); }
void log_fatal(std::string_view c, std::string_view m,
               const std::map<std::string, std::string>& f) { log_emit(LogLevel::FATAL, c, m, f); }

}  // namespace kylin
