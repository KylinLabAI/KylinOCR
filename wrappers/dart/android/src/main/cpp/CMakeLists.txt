# CMakeLists.txt — Android JNI bridge for PaddleOCR (cls + det + rec + ocr).
#
# Builds libsancask_ocr_jni.so that Kotlin calls via System.loadLibrary.
# Compiles all C++ sources directly into a single .so (simpler than linking
# against multiple shared libs on Android; avoids extra .so packaging).
#
# Sources included (new folder structure):
#   RotationDetect/PaddleDetect/cls/src/sancask_cls.cpp  — direction classification
#   OCR/PaddleOCR/det/src/sancask_det.cpp                — text detection (DB)
#   OCR/PaddleOCR/rec/src/sancask_rec.cpp                — text recognition (SVTR-LCNet)
#   OCR/PaddleOCR/src/sancask_ocr.cpp                    — combined det + rec pipeline
#
# This CMake is invoked by Gradle's externalNativeBuild (see build.gradle).
cmake_minimum_required(VERSION 3.10)

project(sancask_ocr_jni CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Enable 16KB ELF page alignment for Android 15+ compatibility.
# -z max-page-size=16384 aligns LOAD segments to 16KB (required for devices
#   with 16KB page kernels), while remaining compatible with 4KB pages.
# -z common-page-size=16384 keeps the common page size consistent.
set(CMAKE_SHARED_LINKER_FLAGS "${CMAKE_SHARED_LINKER_FLAGS} -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384")
set(CMAKE_EXE_LINKER_FLAGS "${CMAKE_EXE_LINKER_FLAGS} -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384")

# --- ONNX Runtime Android (prebuilt AAR or manual placement) ---
# Expected at $ONNXRUNTIME_ANDROID_DIR with subdirs:
#   jni/<abi>/libonnxruntime.so
#   headers/
#
# Set via Gradle: -DONNXRUNTIME_ANDROID_DIR=...
if(NOT DEFINED ONNXRUNTIME_ANDROID_DIR)
    message(FATAL_ERROR
        "ONNXRUNTIME_ANDROID_DIR must point to the onnxruntime-android "
        "extracted directory (containing jni/ and headers/).")
endif()

set(ONNXRUNTIME_INCLUDE ${ONNXRUNTIME_ANDROID_DIR}/headers)
set(ONNXRUNTIME_LIB_DIR ${ONNXRUNTIME_ANDROID_DIR}/jni/${ANDROID_ABI})

add_library(onnxruntime SHARED IMPORTED)
set_target_properties(onnxruntime PROPERTIES
    IMPORTED_LOCATION ${ONNXRUNTIME_LIB_DIR}/libonnxruntime.so
)

# --- Core source paths (new folder structure) ---
# Path from wrappers/dart/android/src/main/cpp/ up to sancask_ocr_engine/,
# then into core/local/. (cpp → main → src → android → dart → wrappers → root)
set(CORE_LOCAL_DIR ../../../../../../core/local)
set(COMMON_INCLUDE  ${CORE_LOCAL_DIR}/common/include)

set(CLS_DIR  ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls)
set(OCR_DIR  ${CORE_LOCAL_DIR}/OCR/PaddleOCR)
set(DET_DIR  ${OCR_DIR}/det)
set(REC_DIR  ${OCR_DIR}/rec)

# Build all C++ sources directly into the JNI library (single .so).
# This avoids needing to package libsancask_*.so separately; the combined
# pipeline (sancask_ocr.cpp) calls into det + rec via the same translation
# unit boundary, and the linker resolves them at build time.
add_library(sancask_ocr_jni SHARED
    sancask_jni.cpp
    ${CLS_DIR}/src/sancask_cls.cpp
    ${DET_DIR}/src/sancask_det.cpp
    ${REC_DIR}/src/sancask_rec.cpp
    ${OCR_DIR}/src/sancask_ocr.cpp
)

target_include_directories(sancask_ocr_jni PRIVATE
    ${CLS_DIR}/include
    ${DET_DIR}/include
    ${REC_DIR}/include
    ${OCR_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)

# Find Android log and bitmap libraries
find_library(log-lib log)
find_library(bitmap-lib jnigraphics)

target_link_libraries(sancask_ocr_jni
    onnxruntime
    ${log-lib}
    ${bitmap-lib}
)
