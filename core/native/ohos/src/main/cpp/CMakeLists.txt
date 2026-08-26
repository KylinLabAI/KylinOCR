# CMakeLists.txt — HarmonyOS NEXT NAPI bridge for PaddleOCR cls.
#
# Builds libcls_napi.so that ArkTS (SanCaskOcrCore.ets) loads via:
#   import nativeCls from 'libcls_napi.so'
#
# Links against the shared C++ cls core (core/local/RotationDetect/PaddleDetect/cls) and ONNX Runtime
# for HarmonyOS NEXT. The .so is consumed by hvigor via externalNativeBuild
# (see build-profile.json5 / module build options).
#
# Prerequisites:
#   - HarmonyOS NEXT NDK (provides libace_napi.z.so, libimage_native.so)
#   - ONNX Runtime for HarmonyOS NEXT; set ONNXRUNTIME_OHOS_DIR to its root.
#     Expected layout:
#       include/                          (onnxruntime_cxx_api.h, etc.)
#       libs/<OHOS_ARCH>/libonnxruntime.so
cmake_minimum_required(VERSION 3.5.0)
project(cls_napi CXX)

set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

# --- ONNX Runtime HarmonyOS NEXT (prebuilt) ---
# Set via hvigor: -DONNXRUNTIME_OHOS_DIR=/path/to/onnxruntime-ohos
if(NOT DEFINED ONNXRUNTIME_OHOS_DIR)
    message(FATAL_ERROR
        "ONNXRUNTIME_OHOS_DIR must point to the ONNX Runtime HarmonyOS NEXT "
        "root directory (containing include/ and libs/<arch>/libonnxruntime.so).")
endif()

if(NOT DEFINED OHOS_ARCH)
    message(WARNING "OHOS_ARCH not set; falling back to arm64-v8a for ONNX Runtime path.")
    set(OHOS_ARCH arm64-v8a)
endif()

set(ONNXRUNTIME_INCLUDE ${ONNXRUNTIME_OHOS_DIR}/include)
set(ONNXRUNTIME_LIB_DIR ${ONNXRUNTIME_OHOS_DIR}/libs/${OHOS_ARCH})

add_library(onnxruntime SHARED IMPORTED)
set_target_properties(onnxruntime PROPERTIES
    IMPORTED_LOCATION ${ONNXRUNTIME_LIB_DIR}/libonnxruntime.so
)

# --- Shared PaddleOCR C++ core (compiled directly into the .so) ---
# Relative path from this cpp/ dir back to core/local/:
#   cpp/ -> main/ -> src/ -> ohos/ -> native/ -> core/ -> core/local
set(CORE_LOCAL_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../../../../local)
set(COMMON_INCLUDE ${CORE_LOCAL_DIR}/common/include)

add_library(cls_napi SHARED
    sancask_cls_napi.cpp
    ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls/src/sancask_cls.cpp
)

target_include_directories(cls_napi PRIVATE
    ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)

# --- Link NAPI framework, PixelMap native API, and ONNX Runtime ---
#   libace_napi.z.so  — NAPI runtime
#   libimage_native.so — OH_PixelMapNative_* APIs (pixelmap_native.h)
target_link_libraries(cls_napi PUBLIC
    libace_napi.z.so
    libimage_native.so
    onnxruntime
)
