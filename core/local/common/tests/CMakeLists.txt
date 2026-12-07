# Standalone redaction conformance test for the unified logger
# (common/src/kylin_log.cpp) — needs only the KylinMask C SDK, no ONNX
# Runtime, so it can build and run in CI without model/inference deps.
#
# Usage:
#   cmake -S core/local/common/tests -B build/redact-test -DKYLINMASK_ROOT=/path/to/kylinmask-sdk
#   cmake --build build/redact-test --config Release
#   ctest --test-dir build/redact-test
#
# KYLINMASK_ROOT layout: include/kylinmask.h + include/kylinmask.hpp and
# lib/ with the kylinmask import/shared library. On Windows the DLL is copied
# beside the test binary at build time; no PATH entry is required.
cmake_minimum_required(VERSION 3.22)
project(kylin_log_redact_test CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_library(KYLINMASK_LIB kylinmask
    HINTS ${KYLINMASK_ROOT}/lib)
find_path(KYLINMASK_INCLUDE kylinmask.hpp
    HINTS ${KYLINMASK_ROOT}/include)
if(NOT KYLINMASK_LIB OR NOT KYLINMASK_INCLUDE)
    message(FATAL_ERROR
        "KylinMask not found; set KYLINMASK_ROOT (include/ + lib/).")
endif()
message(STATUS "KylinMask lib: ${KYLINMASK_LIB}")
message(STATUS "KylinMask include: ${KYLINMASK_INCLUDE}")

add_executable(kylin_log_redact_test
    kylin_log_redact_test.cpp
    ../src/kylin_log.cpp)
target_include_directories(kylin_log_redact_test PRIVATE
    ../include
    ${KYLINMASK_INCLUDE})
target_link_libraries(kylin_log_redact_test ${KYLINMASK_LIB})

enable_testing()
add_test(NAME redact COMMAND kylin_log_redact_test)
# Hermetic runtime: the app-owned DLL is staged beside the test binary, so
# Windows uses its standard executable-directory lookup. Never inject PATH.
if(WIN32)
  get_filename_component(KYLINMASK_LIBDIR "${KYLINMASK_LIB}" DIRECTORY)
  set(KYLINMASK_DLL "${KYLINMASK_LIBDIR}/kylinmask.dll")
  if(NOT EXISTS "${KYLINMASK_DLL}")
    message(FATAL_ERROR "kylinmask.dll not found in ${KYLINMASK_LIBDIR}")
  endif()
  add_custom_command(TARGET kylin_log_redact_test POST_BUILD
      COMMAND ${CMAKE_COMMAND} -E copy_if_different
              "${KYLINMASK_DLL}" "$<TARGET_FILE_DIR:kylin_log_redact_test>/")
endif()
