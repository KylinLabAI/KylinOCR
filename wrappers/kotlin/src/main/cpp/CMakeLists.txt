# CMakeLists.txt — Android JNI bridge for the KylinOCR C ABI.
#
# Builds libkylin_ocr_jni.so, the only native target in this binding. It links
# the prebuilt core libraries and ONNX Runtime; it never compiles core sources
# and never reimplements OCR in Kotlin.
#
# Required inputs (Gradle forwards them from -Pkylin.* properties):
#   KYLIN_CORE_DIR         staged core root: include/kylin/{cls,det,rec,ocr,common}
#                          and lib/libkylin_{cls,det,rec,ocr}.so
#   ONNXRUNTIME_ANDROID_DIR onnxruntime-android root: headers/ + jni/<abi>/*.so
#   KYLINMASK_ANDROID_DIR   kylinmask android SDK root: include/kylinmask.hpp
cmake_minimum_required(VERSION 3.22.1)

project(kylin_ocr_jni CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# 16 KB ELF page alignment (Android 15+); stays compatible with 4 KB devices.
set(CMAKE_SHARED_LINKER_FLAGS "${CMAKE_SHARED_LINKER_FLAGS} -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384")

# --- staged core -----------------------------------------------------------
if(NOT DEFINED KYLIN_CORE_DIR OR KYLIN_CORE_DIR STREQUAL "")
    message(FATAL_ERROR
        "KYLIN_CORE_DIR is not set. Point it at the staged KylinOCR core "
        "(include/kylin/** + lib/libkylin_*.so), e.g. "
        "-DKYLIN_CORE_DIR=<stage>/include/.. — pass it from Gradle with "
        "-Pkylin.core.dir=<dir>.")
endif()
get_filename_component(KYLIN_CORE_DIR "${KYLIN_CORE_DIR}" ABSOLUTE)
if(NOT EXISTS "${KYLIN_CORE_DIR}/include/kylin/ocr/kylin_ocr.h")
    message(FATAL_ERROR
        "KYLIN_CORE_DIR=${KYLIN_CORE_DIR} is not a staged core: expected "
        "include/kylin/ocr/kylin_ocr.h.")
endif()

set(KYLIN_INCLUDE_DIRS
    ${KYLIN_CORE_DIR}/include/kylin/cls
    ${KYLIN_CORE_DIR}/include/kylin/det
    ${KYLIN_CORE_DIR}/include/kylin/rec
    ${KYLIN_CORE_DIR}/include/kylin/ocr
    ${KYLIN_CORE_DIR}/include/kylin/common
    ${KYLIN_CORE_DIR}/include/kylin/facade
)

foreach(_module cls det rec ocr ocr_facade)
    set(_lib "${KYLIN_CORE_DIR}/lib/libkylin_${_module}.so")
    if(NOT EXISTS "${_lib}")
        message(FATAL_ERROR
            "staged core library missing: ${_lib}. Set -Pkylin.core.dir to the "
            "stage root that contains lib/libkylin_*.so.")
    endif()
    add_library(kylin_${_module} SHARED IMPORTED)
    set_target_properties(kylin_${_module} PROPERTIES IMPORTED_LOCATION "${_lib}")
endforeach()

# --- ONNX Runtime ----------------------------------------------------------
if(NOT DEFINED ONNXRUNTIME_ANDROID_DIR OR ONNXRUNTIME_ANDROID_DIR STREQUAL "")
    message(FATAL_ERROR
        "ONNXRUNTIME_ANDROID_DIR is not set. Point it at the extracted "
        "onnxruntime-android directory (headers/ + jni/<abi>/libonnxruntime.so); "
        "pass -Pkylin.ort.dir=<dir> from Gradle.")
endif()
get_filename_component(ONNXRUNTIME_ANDROID_DIR "${ONNXRUNTIME_ANDROID_DIR}" ABSOLUTE)
set(ONNXRUNTIME_INCLUDE ${ONNXRUNTIME_ANDROID_DIR}/headers)
set(ONNXRUNTIME_LIB ${ONNXRUNTIME_ANDROID_DIR}/jni/${ANDROID_ABI}/libonnxruntime.so)
if(NOT EXISTS "${ONNXRUNTIME_LIB}")
    message(FATAL_ERROR
        "ONNX Runtime android library missing: ${ONNXRUNTIME_LIB}. Expected "
        "headers/ and jni/${ANDROID_ABI}/libonnxruntime.so under "
        "ONNXRUNTIME_ANDROID_DIR.")
endif()
add_library(onnxruntime SHARED IMPORTED)
set_target_properties(onnxruntime PROPERTIES IMPORTED_LOCATION "${ONNXRUNTIME_LIB}")

# --- kylinmask SDK ---------------------------------------------------------
if(NOT DEFINED KYLINMASK_ANDROID_DIR OR KYLINMASK_ANDROID_DIR STREQUAL "")
    message(FATAL_ERROR
        "KYLINMASK_ANDROID_DIR is not set. Point it at the kylinmask android SDK "
        "root (include/kylinmask.hpp + lib/); pass -Pkylin.kylinmask.dir=<dir> "
        "from Gradle. The staged core links KylinMask, so its headers must be "
        "available to this build.")
endif()
get_filename_component(KYLINMASK_ANDROID_DIR "${KYLINMASK_ANDROID_DIR}" ABSOLUTE)
if(NOT EXISTS "${KYLINMASK_ANDROID_DIR}/include/kylinmask.h"
        AND NOT EXISTS "${KYLINMASK_ANDROID_DIR}/include/kylinmask.hpp")
    message(FATAL_ERROR
        "KYLINMASK_ANDROID_DIR=${KYLINMASK_ANDROID_DIR} is missing "
        "include/kylinmask.h (or kylinmask.hpp).")
endif()

# The staged core already carries KylinMask; link the archive only when the SDK
# exposes one, so an unused static archive can never cause duplicate symbols.
set(KYLINMASK_LIB "")
foreach(_candidate
        "${KYLINMASK_ANDROID_DIR}/lib/android-arm64/libkylinmask.a"
        "${KYLINMASK_ANDROID_DIR}/lib/libkylinmask.a")
    if(EXISTS "${_candidate}")
        set(KYLINMASK_LIB "${_candidate}")
        break()
    endif()
endforeach()
if(KYLINMASK_LIB)
    add_library(kylinmask STATIC IMPORTED)
    set_target_properties(kylinmask PROPERTIES IMPORTED_LOCATION "${KYLINMASK_LIB}")
endif()

# --- JNI bridge ------------------------------------------------------------
add_library(kylin_ocr_jni SHARED kylin_jni.cpp facade_jni.cpp)

target_include_directories(kylin_ocr_jni PRIVATE
    ${KYLIN_INCLUDE_DIRS}
    ${KYLINMASK_ANDROID_DIR}/include
    ${ONNXRUNTIME_INCLUDE}
)

find_library(log-lib log)

target_link_libraries(kylin_ocr_jni
    kylin_cls
    kylin_det
    kylin_rec
    kylin_ocr
    kylin_ocr_facade
    onnxruntime
    ${log-lib}
)
if(KYLINMASK_LIB)
    target_link_libraries(kylin_ocr_jni kylinmask)
endif()
