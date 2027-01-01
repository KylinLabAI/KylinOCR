# CMakeLists.txt — builds the Kylin PaddleOCR shared core.
#
# Folder structure (new):
#   core/local/
#     common/include/                      — shared headers (image, geometry)
#     RotationDetect/PaddleDetect/cls/     — direction classification (180°)
#     OCR/PaddleOCR/
#       det/                                — text detection (DB)
#       rec/                                — text recognition (SVTR-LCNet)
#       src/kylin_ocr.cpp                 — combined det + rec pipeline
#
# This produces four shared libraries:
#   - libkylin_cls.so  — direction classification (RotationDetect)
#   - libkylin_det.so  — text detection
#   - libkylin_rec.so  — text recognition
#   - libkylin_ocr.so  — combined det + rec pipeline (links det + rec)
#
# Each platform links the appropriate library and calls the C API via its
# native interop (JNI on Android, C interop on iOS/macOS, P/Invoke on Windows,
# NAPI on HarmonyOS NEXT).
#
# Prerequisites:
#   - ONNX Runtime installed (set ONNXRUNTIME_LIBDIR and ONNXRUNTIME_INCLUDE_DIR)
#   - KylinMask C SDK — log redaction (set KYLINMASK_ROOT containing
#     include/kylinmask.h + kylinmask.hpp and lib/ with the kylinmask library;
#     or KYLINMASK_LIBDIR / KYLINMASK_INCLUDE_DIR)
#   - C++14 compiler
#
# Usage:
#   mkdir build && cd build
#   cmake .. \
#     -DONNXRUNTIME_LIBDIR=/path/to/onnxruntime/lib \
#     -DONNXRUNTIME_INCLUDE_DIR=/path/to/onnxruntime/include
#   cmake --build . --config Release
cmake_minimum_required(VERSION 3.14)
project(kylin_ocr_local CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# iOS ships a STATIC core (F-03). A dylib inside an app bundle has no stable
# @rpath slot and dynamic loading of downloaded code is forbidden, so consumers
# (SwiftPM binary target / XCFramework) link the archive into the app. Every
# other target keeps the shared-library deliverable the wrappers dlopen.
# `build.py` drives the iOS slice with `-DCMAKE_OSX_SYSROOT=iphoneos` without a
# toolchain file, so CMAKE_SYSTEM_NAME stays "Darwin"; testing the system name
# alone would leave the iOS slice shared. CMake also normalizes the sysroot to
# the full SDK path (/Applications/…/iPhoneOS26.5.sdk), which the old
# case-sensitive `iphone` regex never matched — that silently shipped the iOS
# core as .dylib despite this rule (F-03 regression). The quoted-operand form is
# required: CMake's `if(VAR MATCHES ...)` does not dereference through the
# bracket expression the way `"${VAR}"` does. Match the path so both the device
# (iPhoneOS) and simulator (iPhoneSimulator) sysroots select static archives.
if(CMAKE_SYSTEM_NAME STREQUAL "iOS" OR "${CMAKE_OSX_SYSROOT}" MATCHES "iPhone")
    set(KYLIN_CORE_LIB_TYPE STATIC)
else()
    set(KYLIN_CORE_LIB_TYPE SHARED)
endif()
message(STATUS "Kylin core library type: ${KYLIN_CORE_LIB_TYPE}")

# Windows/MSVC does not export symbols from a DLL unless they are marked
# __declspec(dllexport) or a .def file is supplied. Without exports, MSVC
# generates NO import library (.lib) for kylin_det / kylin_rec, and linking
# kylin_ocr against them fails with:
#   LINK : fatal error LNK1181: cannot open input file 'Release\kylin_det.lib'
# On Linux/macOS all symbols are visible by default, which is why this only
# shows up on Windows. Let CMake auto-export every symbol (correct for a
# C-ABI surface like ours — no C++ types cross the boundary).
set(CMAKE_WINDOWS_EXPORT_ALL_SYMBOLS ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

# --- Optional sanitizer build (plan §5.3: C10/C12 evidence) ---
# `scripts/build.py --config asan` passes -DKYLIN_SANITIZE=address and
# `--config tsan` passes -DKYLIN_SANITIZE=thread, so the E2E gate gets an
# instrumented core+sample without a second build script. The MSVC branch below
# only implements address (cl.exe has no ThreadSanitizer); the PLATFORM
# RESTRICTION lives in one place — build.py rejects `--config tsan` on any
# non-Linux target — so a race-checked build can never silently degrade to an
# uninstrumented one here.
set(KYLIN_SANITIZE "" CACHE STRING "Enable a compiler sanitizer (address|thread)")
if(KYLIN_SANITIZE)
    if(MSVC)
        # cl.exe takes /fsanitize=address at compile time and emits the
        # /DEFAULTLIB:clang_rt.asan_dynamic-* directive itself; link.exe rejects
        # the same switch (LNK4044), so it must NOT be added to the link line.
        # `thread` has no MSVC runtime at all: refuse it instead of silently
        # building AddressSanitizer under a TSan request (build.py already fails
        # closed; this guard covers a direct cmake invocation).
        if(NOT KYLIN_SANITIZE STREQUAL "address")
            message(FATAL_ERROR "KYLIN_SANITIZE='${KYLIN_SANITIZE}' is not supported by MSVC (only 'address')")
        endif()
        add_compile_options(/fsanitize=address)
    else()
        add_compile_options(-fsanitize=${KYLIN_SANITIZE} -fno-omit-frame-pointer -g)
        add_link_options(-fsanitize=${KYLIN_SANITIZE})
    endif()
    message(STATUS "Kylin sanitizer: ${KYLIN_SANITIZE}")
endif()

# --- ONNX Runtime discovery ---
# Both dependency roots below are absolute HOST paths handed in by the caller.
# They must not be re-rooted into the TARGET sysroot: the OHOS SDK toolchain sets
# CMAKE_FIND_ROOT_PATH_MODE_{LIBRARY,INCLUDE} to ONLY *after* the caller's
# -D...=BOTH, so the toolchain value wins and a plain HINTS lookup silently
# misses the host path. NO_CMAKE_FIND_ROOT_PATH opt-outs are therefore explicit.
find_library(ONNXRUNTIME_LIB onnxruntime
    HINTS ${ONNXRUNTIME_LIBDIR} ENV ONNXRUNTIME_LIBDIR
    NO_CMAKE_FIND_ROOT_PATH)
# A cross toolchain whose target system ships no Platform/<name>.cmake (OHOS in
# CMake 3.28) keeps the HOST library suffix list, so on a Windows host the
# search above only tries `.lib`/`.dll` and cannot see a target-ABI `.so`.
# Fall back to the explicit file in the same directory: the extension is
# authoritative, and any ABI mismatch then fails at link time, loudly.
if(NOT ONNXRUNTIME_LIB AND ONNXRUNTIME_LIBDIR)
    foreach(_ort_name libonnxruntime.so libonnxruntime.dylib onnxruntime.dll)
        if(EXISTS "${ONNXRUNTIME_LIBDIR}/${_ort_name}")
            set(ONNXRUNTIME_LIB "${ONNXRUNTIME_LIBDIR}/${_ort_name}")
            break()
        endif()
    endforeach()
endif()
if(NOT ONNXRUNTIME_LIB)
    message(FATAL_ERROR
        "ONNX Runtime library not found. Set ONNXRUNTIME_LIBDIR to the "
        "directory containing libonnxruntime.so/.dylib/onnxruntime.lib.")
endif()

find_path(ONNXRUNTIME_INCLUDE onnxruntime_cxx_api.h
    HINTS ${ONNXRUNTIME_INCLUDE_DIR} ENV ONNXRUNTIME_INCLUDE_DIR
          ${ONNXRUNTIME_LIBDIR}/../include
    NO_CMAKE_FIND_ROOT_PATH)
if(NOT ONNXRUNTIME_INCLUDE)
    message(FATAL_ERROR "ONNX Runtime headers not found.")
endif()

message(STATUS "ONNX Runtime lib: ${ONNXRUNTIME_LIB}")
message(STATUS "ONNX Runtime include: ${ONNXRUNTIME_INCLUDE}")

# --- KylinMask discovery (log redaction; the only external C++ dependency) ---
# A' (layered model): the store assembles the core slice for THIS host one level
# deeper, at <root>/lib/<os>-<arch>/ (e.g. lib/darwin-x64/libkylinmask.dylib),
# rather than flat under lib/. Hint the flat dir (a legacy fat package) AND every
# per-slug subdirectory, so both layouts resolve.
file(GLOB _kylinmask_lib_slots LIST_DIRECTORIES true "${KYLINMASK_ROOT}/lib/*")
find_library(KYLINMASK_LIB kylinmask
    HINTS ${KYLINMASK_ROOT}/lib ${_kylinmask_lib_slots}
    NO_CMAKE_FIND_ROOT_PATH)
if(NOT KYLINMASK_LIB)
    # Same two cross-build effects as ONNXRUNTIME above (sysroot re-rooting +
    # host suffix list). Take the first explicit file in the slice slots; a
    # shared object wins so the OHOS/android rows keep normal .so linkage.
    foreach(_km_dir ${KYLINMASK_ROOT}/lib ${_kylinmask_lib_slots})
        foreach(_km_name libkylinmask.so libkylinmask.a libkylinmask.dylib kylinmask.lib)
            if(EXISTS "${_km_dir}/${_km_name}")
                set(KYLINMASK_LIB "${_km_dir}/${_km_name}")
                break()
            endif()
        endforeach()
        if(KYLINMASK_LIB)
            break()
        endif()
    endforeach()
endif()
if(NOT KYLINMASK_LIB)
    message(FATAL_ERROR
        "KylinMask library not found. Set KYLINMASK_ROOT to the SDK root "
        "containing lib/<os>-<arch>/libkylinmask (kylinmask.dll.lib on Windows).")
endif()
find_path(KYLINMASK_INCLUDE kylinmask.hpp
    HINTS ${KYLINMASK_ROOT}/include
    NO_CMAKE_FIND_ROOT_PATH)
if(NOT KYLINMASK_INCLUDE)
    message(FATAL_ERROR
        "KylinMask headers not found (need kylinmask.h and kylinmask.hpp "
        "in the same include dir).")
endif()

message(STATUS "KylinMask lib: ${KYLINMASK_LIB}")
message(STATUS "KylinMask include: ${KYLINMASK_INCLUDE}")

# Common include dir (kylin_image.h, kylin_geometry.h)
set(COMMON_INCLUDE ${CMAKE_CURRENT_SOURCE_DIR}/common/include)
# Common source (unified local-file logger, skills/logger-architect contract)
set(COMMON_SRC ${CMAKE_CURRENT_SOURCE_DIR}/common/src/kylin_log.cpp)

# --- Optional cloud module (TODO-020) ---
# Cloud is additive: offline-only consumers build exactly the four local
# libraries above. A CURL/TLS backend is required for `kylin_cloud_*`; when it
# is absent the target is not built and wrappers report an unavailable core
# library instead of falling back to a language-level HTTP client.
set(CLOUD_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../cloud)
# Android cross-builds: find_package(CURL) leaks the host's archive
# (e.g. /opt/local/lib/libcurl.a is neither ET_REL nor NDK bitcode) and no
# Android curl slice is provisioned, so the cloud module stays unbuilt there
# instead of linking a host ABI library into a mobile target (the same
# never-link-a-sibling-slice rule build.py enforces for KylinMask).
set(KYLIN_CURL_SEARCH TRUE)
if(ANDROID)
    set(KYLIN_CURL_SEARCH FALSE)
elseif(APPLE)
    # System/MacPorts libcurl is a host slice. Never probe it for an Apple
    # cross build (iOS/tvOS/watchOS sysroot) or a different macOS arch
    # (e.g. darwin-arm64 on an x86_64 builder), or the link picks a foreign
    # architecture and fails with undefined _curl_* symbols.
    string(TOLOWER "${CMAKE_OSX_SYSROOT}" _kylin_osx_sysroot_lower)
    if(NOT CMAKE_SYSTEM_NAME STREQUAL "Darwin" OR
       _kylin_osx_sysroot_lower MATCHES "(iphone|appletv|watch|xr)")
        # `-DCMAKE_OSX_SYSROOT=iphoneos` keeps CMAKE_SYSTEM_NAME=Darwin because no
        # toolchain file is used; the sysroot is the authoritative iOS/tvOS/watchOS
        # cross-compile signal. Never probe host libcurl for those mobile targets.
        set(KYLIN_CURL_SEARCH FALSE)
    elseif(CMAKE_OSX_ARCHITECTURES)
        string(REPLACE ";" "|" _kylin_osx_arch_regex "${CMAKE_OSX_ARCHITECTURES}")
        if(NOT CMAKE_HOST_SYSTEM_PROCESSOR MATCHES "^(${_kylin_osx_arch_regex})$")
            set(KYLIN_CURL_SEARCH FALSE)
        endif()
    endif()
elseif(NOT WIN32 AND CMAKE_CROSSCOMPILING)
    # Other cross targets (e.g. OHOS) must not probe the host's libcurl either.
    set(KYLIN_CURL_SEARCH FALSE)
endif()
if(KYLIN_CURL_SEARCH)
    find_package(CURL QUIET)
endif()
if(CURL_FOUND)
    add_library(kylin_cloud ${KYLIN_CORE_LIB_TYPE}
        ${CLOUD_DIR}/src/kylin_cloud.cpp
        ${CLOUD_DIR}/src/http_client.cpp
    )
    target_include_directories(kylin_cloud PRIVATE
        ${CLOUD_DIR}/include
        ${COMMON_INCLUDE}
        ${CURL_INCLUDE_DIRS}
    )
    target_compile_definitions(kylin_cloud PRIVATE KYLIN_CLOUD_WITH_CURL)
    target_link_libraries(kylin_cloud ${CURL_LIBRARIES})
    if(APPLE)
        find_library(FOUNDATION_LIB Foundation)
        if(FOUNDATION_LIB)
            target_link_libraries(kylin_cloud ${FOUNDATION_LIB})
        endif()
        set_target_properties(kylin_cloud PROPERTIES
            INSTALL_RPATH "@loader_path"
            INSTALL_RPATH_USE_LINK_PATH FALSE
            BUILD_WITH_INSTALL_RPATH FALSE
            MACOSX_RPATH ON
        )
    endif()
    install(TARGETS kylin_cloud
        LIBRARY DESTINATION lib
        ARCHIVE DESTINATION lib
        RUNTIME DESTINATION lib
    )
    install(DIRECTORY ${CLOUD_DIR}/include/ DESTINATION include/kylin/cloud)
elseif(WIN32)
    # Windows ships WinHTTP with the OS SDK: a TLS-capable transport, selected
    # explicitly at configure time. No insecure pure-C++ fallback is introduced.
    add_library(kylin_cloud ${KYLIN_CORE_LIB_TYPE}
        ${CLOUD_DIR}/src/kylin_cloud.cpp
        ${CLOUD_DIR}/src/http_client.cpp
    )
    target_include_directories(kylin_cloud PRIVATE
        ${CLOUD_DIR}/include
        ${COMMON_INCLUDE}
    )
    target_compile_definitions(kylin_cloud PRIVATE KYLIN_CLOUD_WITH_WINHTTP)
    target_link_libraries(kylin_cloud winhttp)
    install(TARGETS kylin_cloud
        LIBRARY DESTINATION lib
        ARCHIVE DESTINATION lib
        RUNTIME DESTINATION lib
    )
    install(DIRECTORY ${CLOUD_DIR}/include/ DESTINATION include/kylin/cloud)
else()
    message(STATUS "CURL/TLS backend not found; libkylin_cloud will not be built")
endif()

# Module paths (new folder structure)
set(CLS_DIR       ${CMAKE_CURRENT_SOURCE_DIR}/RotationDetect/PaddleDetect/cls)
set(OCR_DIR       ${CMAKE_CURRENT_SOURCE_DIR}/OCR/PaddleOCR)
set(DET_DIR       ${OCR_DIR}/det)
set(REC_DIR       ${OCR_DIR}/rec)

# --- cls library (direction classification, RotationDetect) ---
add_library(kylin_cls ${KYLIN_CORE_LIB_TYPE}
    ${CLS_DIR}/src/kylin_cls.cpp
)
target_include_directories(kylin_cls PRIVATE
    ${CLS_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(kylin_cls ${ONNXRUNTIME_LIB})

# --- det library (text detection, DB) ---
add_library(kylin_det ${KYLIN_CORE_LIB_TYPE}
    ${DET_DIR}/src/kylin_det.cpp
)
target_include_directories(kylin_det PRIVATE
    ${DET_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(kylin_det ${ONNXRUNTIME_LIB})

# --- rec library (text recognition, SVTR-LCNet) ---
add_library(kylin_rec ${KYLIN_CORE_LIB_TYPE}
    ${REC_DIR}/src/kylin_rec.cpp
)
target_include_directories(kylin_rec PRIVATE
    ${REC_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
)
target_link_libraries(kylin_rec ${ONNXRUNTIME_LIB})

# --- ocr library (combined det + rec pipeline) ---
# Static link against det + rec objects so the combined lib is self-contained
# and consumers only need to link libkylin_ocr (plus cls separately).
add_library(kylin_ocr ${KYLIN_CORE_LIB_TYPE}
    ${OCR_DIR}/src/kylin_ocr.cpp
    ${COMMON_SRC}
)
target_include_directories(kylin_ocr PRIVATE
    ${OCR_DIR}/include
    ${DET_DIR}/include
    ${REC_DIR}/include
    ${COMMON_INCLUDE}
    ${ONNXRUNTIME_INCLUDE}
    ${KYLINMASK_INCLUDE}
)
# Link the det and rec targets; their exports are consumed by kylin_ocr.
target_link_libraries(kylin_ocr
    kylin_det
    kylin_rec
    ${ONNXRUNTIME_LIB}
    ${KYLINMASK_LIB}
)
# Apple platforms: ONNX Runtime's iOS framework carries the CoreML execution
# provider, which references Foundation / Objective-C runtime symbols
# (_NSLog, NSString, NSFileManager, NSTemporaryDirectory, ...). A plain C++
# dylib does not link Foundation automatically, so those symbols surface as
# undefined at link time. Link Foundation for every Apple target (the ObjC
# runtime is pulled in transitively); it is a no-op on the macOS host build
# because libonnxruntime.dylib already resolves Foundation itself.
if(APPLE)
    find_library(FOUNDATION_LIB Foundation)
    foreach(_t kylin_cls kylin_det kylin_rec kylin_ocr)
        target_link_libraries(${_t} ${FOUNDATION_LIB})
        # F-04: the published slice must load on a consumer machine. Every
        # inter-library reference resolves through @loader_path (the same lib/
        # directory), never through a build-machine path or a Homebrew prefix.
        # INSTALL_RPATH_USE_LINK_PATH is OFF so `cmake --install` does not
        # re-add the dependency directories it linked from; scripts/build.py
        # additionally rewrites any absolute LC_ID_DYLIB / LC_LOAD_DYLIB entry
        # left by a pre-built dependency (see _fix_darwin_rpaths).
        set_target_properties(${_t} PROPERTIES
            INSTALL_RPATH "@loader_path"
            INSTALL_RPATH_USE_LINK_PATH FALSE
            BUILD_WITH_INSTALL_RPATH FALSE
            MACOSX_RPATH ON
        )
    endforeach()
endif()
# KylinMask's windows-x64 slice is a RUST STATIC LIB (rustc codegen units), so
# linking it drags in Rust's std — which on MSVC needs the Windows system import
# libraries a plain C/C++ link does not pull in. Every LNK2019 in pipeline #18's
# final kylin_ocr.dll link maps onto exactly three of them:
#   ws2_32   — every Winsock symbol (closesocket, WSAStartup, getaddrinfo, ...)
#   ntdll    — the Nt* file/pipe APIs (NtReadFile, NtCreateFile,
#              NtCreateNamedPipeFile, RtlNtStatusToDosError, ...)
#   userenv  — GetUserProfileDirectoryW
# kernel32/advapi32 and the CRT are linked by default. Scoped to WIN32: the
# darwin/linux slices are dynamic (dylib/so) and need nothing extra.
if(WIN32)
    target_link_libraries(kylin_ocr ws2_32 ntdll userenv)
endif()

# --- Generic OCR facade (TODO-021) ---
# Additive to the four frozen low-level libraries: consumers that do not use the
# facade still load only cls/det/rec/ocr. The facade links the combined OCR core
# for its built-in local-AI provider; system/cloud providers register through
# the internal SPI.
set(FACADE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../facade)
add_library(kylin_ocr_facade ${KYLIN_CORE_LIB_TYPE}
    ${FACADE_DIR}/src/facade.cpp
    ${COMMON_SRC}
)
target_include_directories(kylin_ocr_facade PRIVATE
    ${FACADE_DIR}/include
    ${OCR_DIR}/include
    ${COMMON_INCLUDE}
    ${KYLINMASK_INCLUDE}
)
target_link_libraries(kylin_ocr_facade kylin_ocr ${KYLINMASK_LIB})
if(TARGET kylin_cloud)
    target_link_libraries(kylin_ocr_facade kylin_cloud)
    target_include_directories(kylin_ocr_facade PRIVATE ${CLOUD_DIR}/include)
    target_compile_definitions(kylin_ocr_facade PRIVATE KYLIN_FACADE_WITH_CLOUD)
endif()
if(APPLE)
    target_link_libraries(kylin_ocr_facade ${FOUNDATION_LIB})
    set_target_properties(kylin_ocr_facade PROPERTIES
        INSTALL_RPATH "@loader_path"
        INSTALL_RPATH_USE_LINK_PATH FALSE
        BUILD_WITH_INSTALL_RPATH FALSE
        MACOSX_RPATH ON
    )
endif()

# --- Install ---
install(TARGETS kylin_cls kylin_det kylin_rec kylin_ocr kylin_ocr_facade
    LIBRARY DESTINATION lib
    ARCHIVE DESTINATION lib
    # Windows: RUNTIME is the .dll, ARCHIVE is the import .lib. Both must land
    # in lib/ — scripts/build.py's install prefix carries `lib` + `include`, and
    # the packaging step maps that flat `lib/` onto `lib/<os>-<arch>/` while
    # archiving (PackageConfig §6.2), which is where the loader looks.
    # Sending the .dll to bin/ left consumers with import libs but no runtime,
    # so DynamicLibrary.open failed at runtime.
    RUNTIME DESTINATION lib
)
install(DIRECTORY ${CLS_DIR}/include/     DESTINATION include/kylin/cls)
install(DIRECTORY ${DET_DIR}/include/     DESTINATION include/kylin/det)
install(DIRECTORY ${REC_DIR}/include/     DESTINATION include/kylin/rec)
install(DIRECTORY ${OCR_DIR}/include/     DESTINATION include/kylin/ocr)
install(DIRECTORY common/include/         DESTINATION include/kylin/common)
install(DIRECTORY ${FACADE_DIR}/include/ DESTINATION include/kylin/facade)
