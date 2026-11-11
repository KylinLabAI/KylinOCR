# sampleLinuxCppTest — the first E2E sample (plan §4.3, Phase 0).
#
# A command-line tool that links the ALREADY-STAGED core and runs the case set.
# It never builds the core itself: `scripts/build.py build --lang cpp` produces
# `build/<slug>/<config>/stage` and this project consumes only that tree.
#
#   cmake -S samples/sampleLinuxCppTest -B build/<slug>/<config>/obj/sample \
#         -DKYLIN_OCR_STAGE=build/<slug>/<config>/stage
#   cmake --build build/<slug>/<config>/obj/sample
cmake_minimum_required(VERSION 3.14)
project(sampleLinuxCppTest CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# The sample is instrumented alongside the core under `--config asan` or
# `--config tsan` (plan §5.3): the caller buffers C12/C18 assert on live in this
# process, so the executable must carry the same sanitizer. `thread` reaches this
# branch verbatim; build.py restricts it to Linux before configure.
if(KYLIN_SANITIZE)
    if(MSVC)
        # Compile-time only: cl.exe adds the ASan runtime default-library itself,
        # while link.exe rejects /fsanitize (LNK4044). `thread` has no MSVC
        # runtime, so refuse it rather than silently building ASan.
        if(NOT KYLIN_SANITIZE STREQUAL "address")
            message(FATAL_ERROR "KYLIN_SANITIZE='${KYLIN_SANITIZE}' is not supported by MSVC (only 'address')")
        endif()
        add_compile_options(/fsanitize=address)
    else()
        add_compile_options(-fsanitize=${KYLIN_SANITIZE} -fno-omit-frame-pointer -g)
        add_link_options(-fsanitize=${KYLIN_SANITIZE})
    endif()
endif()

if(NOT KYLIN_OCR_STAGE)
    message(FATAL_ERROR
        "KYLIN_OCR_STAGE must point at the staged core (build/<slug>/<config>/stage).")
endif()
get_filename_component(KYLIN_OCR_STAGE "${KYLIN_OCR_STAGE}" ABSOLUTE)

set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
# Multi-config generators (Visual Studio / Xcode) append the configuration to
# the runtime output directory unless the per-config variables are set. The
# harness looks for `bin/<exe>`; without these it would be `bin/Release/<exe>`.
foreach(_cfg RELEASE DEBUG RELWITHDEBINFO MINSIZEREL)
    set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_${_cfg} ${CMAKE_BINARY_DIR}/bin)
endforeach()

find_library(KYLIN_OCR_LIB NAMES kylin_ocr HINTS ${KYLIN_OCR_STAGE}/lib NO_DEFAULT_PATH)
find_library(KYLIN_CLS_LIB NAMES kylin_cls HINTS ${KYLIN_OCR_STAGE}/lib NO_DEFAULT_PATH)
find_library(KYLIN_DET_LIB NAMES kylin_det HINTS ${KYLIN_OCR_STAGE}/lib NO_DEFAULT_PATH)
find_library(KYLIN_REC_LIB NAMES kylin_rec HINTS ${KYLIN_OCR_STAGE}/lib NO_DEFAULT_PATH)
foreach(_lib KYLIN_OCR_LIB KYLIN_CLS_LIB KYLIN_DET_LIB KYLIN_REC_LIB)
    if(NOT ${_lib})
        message(FATAL_ERROR
            "Staged core incomplete: ${_lib} not found under ${KYLIN_OCR_STAGE}/lib — "
            "run `scripts/build.py build --lang cpp` first.")
    endif()
endforeach()

add_executable(sampleLinuxCppTest main.cpp)
if(MSVC)
    # The source carries UTF-8 punctuation in comments; MSVC's default code page
    # would otherwise emit C4819 on a Chinese-locale host.
    target_compile_options(sampleLinuxCppTest PRIVATE /utf-8)
endif()
target_include_directories(sampleLinuxCppTest PRIVATE ${KYLIN_OCR_STAGE}/include)
target_link_libraries(sampleLinuxCppTest PRIVATE
    ${KYLIN_CLS_LIB} ${KYLIN_DET_LIB} ${KYLIN_REC_LIB} ${KYLIN_OCR_LIB})
target_link_libraries(sampleLinuxCppTest PRIVATE ${CMAKE_DL_LIBS})
if(WIN32)
    target_link_libraries(sampleLinuxCppTest PRIVATE psapi)
endif()
