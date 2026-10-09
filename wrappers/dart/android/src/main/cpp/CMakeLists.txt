# CMakeLists.txt — Android JNI bridge for PaddleOCR (cls + det + rec + ocr).
#
# Builds libkylin_ocr_jni.so that Kotlin calls via System.loadLibrary.
# Compiles all C++ sources directly into a single .so (simpler than linking
# against multiple shared libs on Android; avoids extra .so packaging).
#
# Sources included (new folder structure):
#   RotationDetect/PaddleDetect/cls/src/kylin_cls.cpp  — direction classification
#   OCR/PaddleOCR/det/src/kylin_det.cpp                — text detection (DB)
#   OCR/PaddleOCR/rec/src/kylin_rec.cpp                — text recognition (SVTR-LCNet)
#   OCR/PaddleOCR/src/kylin_ocr.cpp                    — combined det + rec pipeline
#
# This CMake is invoked by Gradle's externalNativeBuild (see build.gradle).
cmake_minimum_required(VERSION 3.10)

project(kylin_ocr_jni CXX)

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

# --- kylinmask native SDK (android-arm64) ---
# The OCR engine's logging/redaction helpers (kylin_log.cpp) call into the
# kylinmask C++ SDK (kylinmask::Engine, via <kylinmask.hpp>), so the JNI .so
# must link it. The SDK is provisioned by the kylinartifacts system as a symlink
# at the repo root (`vendor/kylinmask`, see kylinartifacts.json). We resolve it
# to a canonical, symlink-free path so the linker does not trip over that
# symlink. We link the STATIC archive (.a) so libkylinmask is baked into
# libkylin_ocr_jni.so — no separate libkylinmask.so needs to be packaged into
# the APK (consistent with the single-.so design above).
get_filename_component(KYLINMASK_DIR
    "${CMAKE_CURRENT_SOURCE_DIR}/../../../../../../vendor/kylinmask" REALPATH)
if(NOT EXISTS "${KYLINMASK_DIR}/lib/android-arm64/libkylinmask.a")
    message(FATAL_ERROR
        "kylinmask SDK not found at ${KYLINMASK_DIR}. Run scripts/pull-kylinmask.py "
        "(see kylinartifacts.json) to provision the vendor/kylinmask symlink.")
endif()
add_library(kylinmask STATIC IMPORTED)
set_target_properties(kylinmask PROPERTIES
    IMPORTED_LOCATION ${KYLINMASK_DIR}/lib/android-arm64/libkylinmask.a
)

# --- Core source paths (new folder structure) ---
# Path from wrappers/dart/android/src/main/cpp/ up to kylin_ocr/,
# then into core/local/. (cpp → main → src → android → dart → wrappers → root)
set(CORE_LOCAL_DIR ../../../../../../core/local)
set(COMMON_INCLUDE  ${CORE_LOCAL_DIR}/common/include)

# kylinmask C++ headers (redaction helpers used by the logging module) live in
# the same SDK (<vendor/kylinmask>/include). Reuse the symlink-free KYLINMASK_DIR
# resolved above.
get_filename_component(KYLINMASK_INCLUDE "${KYLINMASK_DIR}/include" REALPATH)

set(CLS_DIR  ${CORE_LOCAL_DIR}/RotationDetect/PaddleDetect/cls)
set(OCR_DIR  ${CORE_LOCAL_DIR}/OCR/PaddleOCR)
set(DET_DIR  ${OCR_DIR}/det)
set(REC_DIR  ${OCR_DIR}/rec)

# Build all C++ sources directly into the JNI library (single .so).
# This avoids needing to package libkylin_*.so separately; the combined
# pipeline (kylin_ocr.cpp) calls into det + rec via the same translation
# unit boundary, and the linker resolves them at build time.
add_library(kylin_ocr_jni SHARED
    kylin_jni.cpp
    ${CLS_DIR}/src/kylin_cls.cpp
    ${DET_DIR}/src/kylin_det.cpp
    ${REC_DIR}/src/kylin_rec.cpp
    ${OCR_DIR}/src/kylin_ocr.cpp
    ${CORE_LOCAL_DIR}/common/src/kylin_log.cpp
)

target_include_directories(kylin_ocr_jni PRIVATE
    ${CLS_DIR}/include
    ${DET_DIR}/include
    ${REC_DIR}/include
    ${OCR_DIR}/include
    ${COMMON_INCLUDE}
    ${KYLINMASK_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)

# Find Android log and bitmap libraries
find_library(log-lib log)
find_library(bitmap-lib jnigraphics)

target_link_libraries(kylin_ocr_jni
    onnxruntime
    kylinmask
    ${log-lib}
    ${bitmap-lib}
)
