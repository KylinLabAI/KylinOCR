// Redaction conformance test for the unified logger (kylin_log.cpp) after
// the KylinMask C++ SDK migration (migration plan M13). Verifies:
//   - deny-listed key values are replaced with "***" (case-insensitive),
//   - plain keys pass through unchanged,
//   - secrets never appear in the log file,
//   - the unified envelope (timestamp/level/trace_id/...) stays intact.
//
// Logs are redirected to a per-run temp dir — never the real ~/.kylin.
// Checks print and count failures (no <cassert>) so the test behaves the
// same in Debug and Release and never blocks on a CRT assert dialog.

#include "kylin_log.h"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <random>
#include <sstream>
#include <string>

#ifdef _WIN32
#include <windows.h>
#undef ERROR
#else
#include <cstdlib>
#endif

namespace fs = std::filesystem;

static int g_failures = 0;
#define CHECK(cond)                                                        \
  do {                                                                     \
    if (!(cond)) {                                                         \
      std::cerr << "CHECK failed: " #cond " (" __FILE__ << ":" << __LINE__ \
                << ")" << std::endl;                                       \
      ++g_failures;                                                        \
    }                                                                      \
  } while (0)

static void set_env(const char* k, const std::string& v) {
#ifdef _WIN32
  _putenv_s(k, v.c_str());
#else
  setenv(k, v.c_str(), 1);
#endif
}

int main() {
  // Redirect the logger's home dir to an isolated temp dir.
  std::random_device rd;
  fs::path tmp = fs::temp_directory_path() /
                 ("kylin-log-redact-test-" + std::to_string(rd()));
  fs::create_directories(tmp);
  // log_init() only mkdirs the leaf dir; pre-create the .kylin parent.
  fs::create_directories(tmp / ".kylin" / "logs");
#ifdef _WIN32
  set_env("USERPROFILE", tmp.string());
#else
  set_env("HOME", tmp.string());
#endif

  kylin::log_init("redact-test");
  kylin::set_trace_id(std::string(32, 'a'));
  kylin::log_info("test", "emit", {
      {"token", "ghp_secret99"},
      {"Token", "abc"},
      {"API_KEY", "sk-xyz"},
      {"note", "plain text stays"},
      {"phone", "13812345678"},
  });

  // Find the log file written under <tmp>/.kylin/logs.
  fs::path logdir = tmp / ".kylin" / "logs";
  fs::path logfile;
  for (const auto& e : fs::directory_iterator(logdir)) {
    if (e.path().filename().string().rfind("redact-test-", 0) == 0) {
      logfile = e.path();
      break;
    }
  }
  CHECK(!logfile.empty());
  if (logfile.empty()) {
    std::cerr << "no log file written; aborting" << std::endl;
    return 1;
  }

  std::ifstream f(logfile);
  std::stringstream ss;
  ss << f.rdbuf();
  const std::string log = ss.str();
  std::cout << log;

  // Deny-listed keys masked (case-insensitive).
  CHECK(log.find("\"token\":\"***\"") != std::string::npos);
  CHECK(log.find("\"Token\":\"***\"") != std::string::npos);
  CHECK(log.find("\"API_KEY\":\"***\"") != std::string::npos);
  CHECK(log.find("\"phone\":\"***\"") != std::string::npos);
  // Plain key untouched.
  CHECK(log.find("\"note\":\"plain text stays\"") != std::string::npos);
  // No secret ever reaches the file.
  CHECK(log.find("ghp_secret99") == std::string::npos);
  CHECK(log.find("sk-xyz") == std::string::npos);
  CHECK(log.find("13812345678") == std::string::npos);
  // Envelope intact.
  CHECK(log.find("\"level\":\"INFO\"") != std::string::npos);
  CHECK(log.find("\"service\":\"redact-test\"") != std::string::npos);
  CHECK(log.find("\"trace_id\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"") !=
        std::string::npos);
  CHECK(log.find("\"device_id\":\"") != std::string::npos);

  std::error_code ec;
  fs::remove_all(tmp, ec);
  if (g_failures > 0) {
    std::cerr << g_failures << " check(s) FAILED" << std::endl;
    return 1;
  }
  std::cout << "kylin_log redaction test PASSED\n";
  return 0;
}
