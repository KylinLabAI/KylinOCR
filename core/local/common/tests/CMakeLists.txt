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
# lib/ with the kylinmask import/shared library. On Windows the test also
# needs kylinmask.dll on PATH (or beside the test binary) at runtime.
cmake_minimum_required(VERSION 3.22)  # ENVIRONMENT_MODIFICATION in set_tests_properties
project(kylin_log_redact_test CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_library(KYLINMASK_LIB kylinmask
    HINTS ${KYLINMASK_ROOT}/lib ENV KYLINMASK_LIBDIR)
find_path(KYLINMASK_INCLUDE kylinmask.hpp
    HINTS ${KYLINMASK_ROOT}/include ENV KYLINMASK_INCLUDE_DIR)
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
# Hermetic runtime: when linked against the kylinmask cdylib, the DLL must
# be findable at test time. Prepend its directory to PATH without touching
# the rest of the environment.
get_filename_component(KYLINMASK_LIBDIR "${KYLINMASK_LIB}" DIRECTORY)
set_tests_properties(redact PROPERTIES
    ENVIRONMENT_MODIFICATION "PATH=path_list_prepend:${KYLINMASK_LIBDIR}")
