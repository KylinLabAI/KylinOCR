# CMakeLists.txt — builds the SanCask PaddleOCR shared core.
#
# Folder structure (new):
#   core/local/
#     common/include/                      — shared headers (image, geometry)
#     RotationDetect/PaddleDetect/cls/     — direction classification (180°)
#     OCR/PaddleOCR/
#       det/                                — text detection (DB)
#       rec/                                — text recognition (SVTR-LCNet)
#       src/sancask_ocr.cpp                 — combined det + rec pipeline
#
# This produces four shared libraries:
#   - libsancask_cls.so  — direction classification (RotationDetect)
#   - libsancask_det.so  — text detection
#   - libsancask_rec.so  — text recognition
#   - libsancask_ocr.so  — combined det + rec pipeline (links det + rec)
#
# Each platform links the appropriate library and calls the C API via its
# native interop (JNI on Android, C interop on iOS/macOS, P/Invoke on Windows,
# NAPI on HarmonyOS NEXT).
#
# Prerequisites:
#   - ONNX Runtime installed (set ONNXRUNTIME_LIBDIR and ONNXRUNTIME_INCLUDE_DIR)
#   - C++14 compiler
#
# Usage:
#   mkdir build && cd build
#   cmake .. \
#     -DONNXRUNTIME_LIBDIR=/path/to/onnxruntime/lib \
#     -DONNXRUNTIME_INCLUDE_DIR=/path/to/onnxruntime/include
#   cmake --build . --config Release
cmake_minimum_required(VERSION 3.14)
project(sancask_ocr_local CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

# --- ONNX Runtime discovery ---
find_library(ONNXRUNTIME_LIB onnxruntime
    HINTS ${ONNXRUNTIME_LIBDIR} ENV ONNXRUNTIME_LIBDIR)
if(NOT ONNXRUNTIME_LIB)
    message(FATAL_ERROR
        "ONNX Runtime library not found. Set ONNXRUNTIME_LIBDIR to the "
        "directory containing libonnxruntime.so/.dylib/onnxruntime.lib.")
endif()

find_path(ONNXRUNTIME_INCLUDE onnxruntime_cxx_api.h
    HINTS ${ONNXRUNTIME_INCLUDE_DIR} ENV ONNXRUNTIME_INCLUDE_DIR
          ${ONNXRUNTIME_LIBDIR}/../include)
if(NOT ONNXRUNTIME_INCLUDE)
    message(FATAL_ERROR "ONNX Runtime headers not found.")
endif()

message(STATUS "ONNX Runtime lib: ${ONNXRUNTIME_LIB}")
message(STATUS "ONNX Runtime include: ${ONNXRUNTIME_INCLUDE}")

# Common include dir (sancask_image.h, sancask_geometry.h)
set(COMMON_INCLUDE ${CMAKE_CURRENT_SOURCE_DIR}/common/include)
# Common source (unified local-file logger, skills/logger-architect contract)
set(COMMON_SRC ${CMAKE_CURRENT_SOURCE_DIR}/common/src/sancask_log.cpp)

# Module paths (new folder structure)
set(CLS_DIR       ${CMAKE_CURRENT_SOURCE_DIR}/RotationDetect/PaddleDetect/cls)
set(OCR_DIR       ${CMAKE_CURRENT_SOURCE_DIR}/OCR/PaddleOCR)
set(DET_DIR       ${OCR_DIR}/det)
set(REC_DIR       ${OCR_DIR}/rec)

# --- cls library (direction classification, RotationDetect) ---
add_library(sancask_cls SHARED
    ${CLS_DIR}/src/sancask_cls.cpp
)
target_include_directories(sancask_cls PRIVATE
    ${CLS_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(sancask_cls ${ONNXRUNTIME_LIB})

# --- det library (text detection, DB) ---
add_library(sancask_det SHARED
    ${DET_DIR}/src/sancask_det.cpp
)
target_include_directories(sancask_det PRIVATE
    ${DET_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(sancask_det ${ONNXRUNTIME_LIB})

# --- rec library (text recognition, SVTR-LCNet) ---
add_library(sancask_rec SHARED
    ${REC_DIR}/src/sancask_rec.cpp
)
target_include_directories(sancask_rec PRIVATE
    ${REC_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(sancask_rec ${ONNXRUNTIME_LIB})

# --- ocr library (combined det + rec pipeline) ---
# Static link against det + rec objects so the combined lib is self-contained
# and consumers only need to link libsancask_ocr (plus cls separately).
add_library(sancask_ocr SHARED
    ${OCR_DIR}/src/sancask_ocr.cpp
    ${COMMON_SRC}
)
target_include_directories(sancask_ocr PRIVATE
    ${OCR_DIR}/include
    ${DET_DIR}/include
    ${REC_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
# Link the det and rec targets; their exports are consumed by sancask_ocr.
target_link_libraries(sancask_ocr
    sancask_det
    sancask_rec
    ${ONNXRUNTIME_LIB}
)

# --- Install ---
install(TARGETS sancask_cls sancask_det sancask_rec sancask_ocr
    LIBRARY DESTINATION lib
    ARCHIVE DESTINATION lib
    RUNTIME DESTINATION bin
)
install(DIRECTORY ${CLS_DIR}/include/     DESTINATION include/sancask/cls)
install(DIRECTORY ${DET_DIR}/include/     DESTINATION include/sancask/det)
install(DIRECTORY ${REC_DIR}/include/     DESTINATION include/sancask/rec)
install(DIRECTORY ${OCR_DIR}/include/     DESTINATION include/sancask/ocr)
install(DIRECTORY common/include/         DESTINATION include/sancask/common)
