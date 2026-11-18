# CMakeLists.txt — HarmonyOS NEXT NAPI bridges for PaddleOCR cls / det / rec / ocr.
#
# Builds four shared libraries consumed by ArkTS:
#   libcls_napi.so   — direction classification (RotationDetect/PaddleDetect/cls)
#   libdet_napi.so   — text detection (OCR/PaddleOCR/det)
#   librec_napi.so   — text recognition (OCR/PaddleOCR/rec)
#   libocr_napi.so   — combined det + rec pipeline (OCR/PaddleOCR/src)
#
# Each bridge compiles its corresponding shared C++ core sources directly into
# the .so, so ArkTS only loads the NAPI module and needs no separate core link.
#
# Prerequisites:
#   - HarmonyOS NEXT NDK (provides libace_napi.z.so, libimage_native.so)
#   - ONNX Runtime for HarmonyOS NEXT; set ONNXRUNTIME_OHOS_DIR to its root.
#     Expected layout:
#       include/                          (onnxruntime_cxx_api.h, etc.)
#       libs/<OHOS_ARCH>/libonnxruntime.so
#   - KylinMask for HarmonyOS NEXT; set KYLINMASK_OHOS_DIR to its root.
#     Accepted layouts (first match wins):
#       include/                          (kylinmask.h, kylinmask.hpp)
#       lib/<OHOS_ARCH>/libkylinmask.so
#       libs/<OHOS_ARCH>/libkylinmask.so
#       lib/libkylinmask.so               (flat package)
cmake_minimum_required(VERSION 3.5.0)
project(kylin_ocr_napi CXX)

# The PaddleOCR core (kylin_ocr.cpp / kylin_log.cpp) uses C++17.
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

set(OHOS_ARCH "arm64-v8a" CACHE STRING "HarmonyOS target ABI")

# --- ONNX Runtime HarmonyOS NEXT (prebuilt) ---
# Set via hvigor: -DONNXRUNTIME_OHOS_DIR=/path/to/onnxruntime-ohos, or export the
# same name in the environment so a CI row never edits a checked-in build-profile.
if(NOT DEFINED ONNXRUNTIME_OHOS_DIR AND DEFINED ENV{ONNXRUNTIME_OHOS_DIR})
    set(ONNXRUNTIME_OHOS_DIR "$ENV{ONNXRUNTIME_OHOS_DIR}")
endif()
if(NOT DEFINED ONNXRUNTIME_OHOS_DIR)
    message(FATAL_ERROR
        "ONNXRUNTIME_OHOS_DIR must point to the ONNX Runtime HarmonyOS NEXT "
        "root directory (containing include/ and libs/<arch>/libonnxruntime.so).")
endif()

set(ONNXRUNTIME_INCLUDE ${ONNXRUNTIME_OHOS_DIR}/include)
# Accept both the generator's libs/<arch> layout and the flat lib/<arch> one.
set(_onnxruntime_candidates
    ${ONNXRUNTIME_OHOS_DIR}/libs/${OHOS_ARCH}/libonnxruntime.so
    ${ONNXRUNTIME_OHOS_DIR}/lib/${OHOS_ARCH}/libonnxruntime.so
    ${ONNXRUNTIME_OHOS_DIR}/lib/ohos-arm64/libonnxruntime.so
    ${ONNXRUNTIME_OHOS_DIR}/lib/libonnxruntime.so
)
set(ONNXRUNTIME_LIB "")
foreach(_candidate ${_onnxruntime_candidates})
    if(EXISTS "${_candidate}")
        set(ONNXRUNTIME_LIB "${_candidate}")
        break()
    endif()
endforeach()
if(NOT ONNXRUNTIME_LIB)
    message(FATAL_ERROR
        "ONNX Runtime library not found under ${ONNXRUNTIME_OHOS_DIR} "
        "(expected libs/${OHOS_ARCH}/libonnxruntime.so).")
endif()

add_library(onnxruntime SHARED IMPORTED)
set_target_properties(onnxruntime PROPERTIES
    IMPORTED_LOCATION ${ONNXRUNTIME_LIB}
)

# --- KylinMask HarmonyOS NEXT (log redaction; the core's only external dep) ---
if(NOT DEFINED KYLINMASK_OHOS_DIR AND DEFINED ENV{KYLINMASK_OHOS_DIR})
    set(KYLINMASK_OHOS_DIR "$ENV{KYLINMASK_OHOS_DIR}")
endif()
if(NOT DEFINED KYLINMASK_OHOS_DIR)
    message(FATAL_ERROR
        "KYLINMASK_OHOS_DIR must point to the KylinMask HarmonyOS NEXT root "
        "directory (containing include/ and a libkylinmask library).")
endif()

set(KYLINMASK_INCLUDE ${KYLINMASK_OHOS_DIR}/include)
set(_kylinmask_candidates
    ${KYLINMASK_OHOS_DIR}/lib/${OHOS_ARCH}/libkylinmask.so
    ${KYLINMASK_OHOS_DIR}/libs/${OHOS_ARCH}/libkylinmask.so
    ${KYLINMASK_OHOS_DIR}/lib/ohos-arm64/libkylinmask.so
    ${KYLINMASK_OHOS_DIR}/lib/ohos-${OHOS_ARCH}/libkylinmask.so
    ${KYLINMASK_OHOS_DIR}/lib/${OHOS_ARCH}/libkylinmask.a
    ${KYLINMASK_OHOS_DIR}/libs/${OHOS_ARCH}/libkylinmask.a
    ${KYLINMASK_OHOS_DIR}/lib/ohos-arm64/libkylinmask.a
    ${KYLINMASK_OHOS_DIR}/lib/libkylinmask.so
    ${KYLINMASK_OHOS_DIR}/lib/libkylinmask.a
)
set(KYLINMASK_LIB "")
foreach(_candidate ${_kylinmask_candidates})
    if(EXISTS "${_candidate}")
        set(KYLINMASK_LIB "${_candidate}")
        break()
    endif()
endforeach()
if(NOT KYLINMASK_LIB)
    message(FATAL_ERROR
        "KylinMask library not found under ${KYLINMASK_OHOS_DIR} "
        "(expected lib/${OHOS_ARCH}/libkylinmask.so or lib/libkylinmask.so).")
endif()
if(KYLINMASK_LIB MATCHES "\\.a$")
    add_library(kylinmask STATIC IMPORTED)
else()
    add_library(kylinmask SHARED IMPORTED)
endif()
set_target_properties(kylinmask PROPERTIES
    IMPORTED_LOCATION ${KYLINMASK_LIB}
)

# --- Shared PaddleOCR C++ core (compiled directly into each .so) ---
# Relative path from this cpp/ dir back to core/local/:
#   cpp/ -> main/ -> src/ -> ohos/ -> native/ -> core/ -> core/local
set(CORE_LOCAL_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../../../../local)
set(COMMON_INCLUDE ${CORE_LOCAL_DIR}/common/include)
set(COMMON_SRC     ${CORE_LOCAL_DIR}/common/src/kylin_log.cpp)

set(CLS_INCLUDE ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls/include)
set(CLS_SRC     ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls/src/kylin_cls.cpp)

set(OCR_DIR     ${CORE_LOCAL_DIR}/OCR/PaddleOCR)
set(DET_INCLUDE ${OCR_DIR}/det/include)
set(DET_SRC     ${OCR_DIR}/det/src/kylin_det.cpp)
set(REC_INCLUDE ${OCR_DIR}/rec/include)
set(REC_SRC     ${OCR_DIR}/rec/src/kylin_rec.cpp)
set(OCR_INCLUDE ${OCR_DIR}/include)
set(OCR_SRC     ${OCR_DIR}/src/kylin_ocr.cpp)
set(FACADE_INCLUDE ${CORE_LOCAL_DIR}/../facade/include)
set(FACADE_SRC     ${CORE_LOCAL_DIR}/../facade/src/facade.cpp)

# --- Shared settings block: identical compile/link contract for all bridges ---
#   libace_napi.z.so   — NAPI runtime
#   libpixelmap.so    — OH_PixelmapNative_* APIs (pixelmap_native.h)
set(KYLIN_NAPI_INCLUDES
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
    ${KYLINMASK_INCLUDE}
)
set(KYLIN_NAPI_LIBS
    libace_napi.z.so
    libpixelmap.so
    onnxruntime
    kylinmask
)

# cls bridge
add_library(cls_napi SHARED
    kylin_cls_napi.cpp
    ${CLS_SRC}
)
target_include_directories(cls_napi PRIVATE ${CLS_INCLUDE} ${KYLIN_NAPI_INCLUDES})
target_link_libraries(cls_napi PUBLIC ${KYLIN_NAPI_LIBS})

# det bridge
add_library(det_napi SHARED
    kylin_det_napi.cpp
    ${DET_SRC}
)
target_include_directories(det_napi PRIVATE ${DET_INCLUDE} ${KYLIN_NAPI_INCLUDES})
target_link_libraries(det_napi PUBLIC ${KYLIN_NAPI_LIBS})

# rec bridge
add_library(rec_napi SHARED
    kylin_rec_napi.cpp
    ${REC_SRC}
)
target_include_directories(rec_napi PRIVATE ${REC_INCLUDE} ${KYLIN_NAPI_INCLUDES})
target_link_libraries(rec_napi PUBLIC ${KYLIN_NAPI_LIBS})

# ocr bridge — self-contained det + rec pipeline plus the shared logger
add_library(ocr_napi SHARED
    kylin_ocr_napi.cpp
    ${OCR_SRC}
    ${DET_SRC}
    ${REC_SRC}
    ${COMMON_SRC}
)
target_include_directories(ocr_napi PRIVATE
    ${OCR_INCLUDE}
    ${DET_INCLUDE}
    ${REC_INCLUDE}
    ${KYLIN_NAPI_INCLUDES}
)
target_link_libraries(ocr_napi PUBLIC ${KYLIN_NAPI_LIBS})

# generic facade bridge
add_library(facade_napi SHARED
    kylin_facade_napi.cpp
    ${FACADE_SRC}
    ${OCR_SRC}
    ${DET_SRC}
    ${REC_SRC}
    ${COMMON_SRC}
)
target_include_directories(facade_napi PRIVATE
    ${FACADE_INCLUDE}
    ${OCR_INCLUDE}
    ${DET_INCLUDE}
    ${REC_INCLUDE}
    ${KYLIN_NAPI_INCLUDES}
)
target_link_libraries(facade_napi PUBLIC ${KYLIN_NAPI_LIBS})
