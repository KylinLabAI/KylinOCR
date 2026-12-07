# How to build and launch KylinOCR

This guide explains how to rebuild and exercise KylinOCR locally for verification and day-to-day work.

KylinOCR is an **SDK/library**, not a client or a server. It ships a C++ native core (`core/local/`) plus thin wrappers for the declared `--lang` set; `swift` ships as a SwiftPM source package and `java` as a compiled jar. `dev` uses the `sdk` form: it builds the engine (debug) and ends at the staged-artifact banner. The bundled demos under `examples/` are compiled by hand against the staged headers/libs (see each demo's README); the repo declares no single launch command, so `DEV_PLAN.launch` is `None` by declaration.

All commands are run from the repository root. `<platform>` stands for one of the slugs the repo can produce on your host (see Platform notes).

---

## 1. Prerequisites and dependency bootstrap

Required:

- Python 3 (runs `scripts/build.py` and `scripts/pull-kylinmask.py`)
- CMake ≥ 3.14 and a C++17 compiler (the core's `CMakeLists.txt` requires both)
- ONNX Runtime headers and libraries (not vendored in this repo)
- Flutter 3.44.7 / Dart 3.12.2 for `wrappers/dart` and `examples/dart_with_core`
- Access to the private KylinArtifacts store (`GITHUB_TOKEN` and/or `GITEE_TOKEN`)

KylinMask is the repo's only SDK dependency, pinned in `kylinartifacts.json` at `v0.1.0-rc4`. Materialize it before building the core:

```bash
python3 scripts/pull-kylinmask.py
```

This runs `kyart install` and links the verified package at the gitignored `vendor/kylinmask/`. Do not clone KylinArtifacts or copy a binary by hand.

The core build still uses build-time toolchain variables for ONNX Runtime:

| Variable | Purpose | Fallback used by CMake |
|---|---|---|
| `ONNXRUNTIME_INCLUDE_DIR` | ONNX Runtime headers | `${ONNXRUNTIME_LIBDIR}/../include` |
| `ONNXRUNTIME_LIBDIR` | ONNX Runtime libraries | CMake's default search path |

KylinMask is an app-owned module: `scripts/build.py` resolves the gitignored
`vendor/kylinmask` link by default and accepts an explicit `--kylinmask-dir`
build argument for multi-slice CI. No module-location environment variable is
required by build, test, samples or installers.

---

## 2. Build the SDK (the "development build")

`dev` is the build-only entry for this SDK (no runnable example is declared):

```bash
python3 scripts/build.py dev
```

For release-shaped deliverables, build explicitly:

```bash
python3 scripts/build.py build --platform <platform> --lang cpp,dart,python
```

- `--platform` must be pinned explicitly to a slug the build script declares as producible (see Platform notes).
- Without `--version`, the script resolves the repo version from `VERSION` (`0.1.0`).
- Outputs land in `build/<platform>/<config>/` (`release` is the default config).
- A missing ONNX Runtime or KylinMask **skips the `cpp` step locally**; add `--strict` to make any missing toolchain fatal (CI requires it).

Wrapper-only builds can use `--platform any` (e.g. `--lang dart`).

---

## 3. Test

```bash
python3 scripts/build.py test --lang cpp,dart,python
```

What each language runs:

- `cpp` — there is no unit-test suite; the smoke test is a successful core build.
- `dart` — `flutter analyze` + `flutter test` in `wrappers/dart/`.
- `python` — byte-compile plus an import smoke test; the native-library smoke tier runs when the app-owned `build/<platform>/release/stage/lib` holds the core.

Use `--dry-run` on any subcommand to print the commands without side effects.

---

## 4. Run the bundled demos (the closest thing to "launch")

### 4.1 C++ demo, direct C ABI

Build the core first, then compile and run the demo against the staged headers and libraries:

```bash
cd examples/core_only_cpp
```

The compiler invocation differs per platform; the form documented by the repo's demo is in Platform notes.

The demo expects a raw RGB (HWC) file; it exits `0` on success, `1` on a runtime error, `2` on a usage error.

### 4.2 Dart demo, direct C ABI

```bash
cd examples/dart_with_core
dart pub get
dart run bin/dart_with_core.dart <path-to-raw-rgb> [<cls-model.onnx>]
```

If the native libraries are not found at runtime, see Platform notes.

The Dart wrapper is FFI glue only (TODO-013), so `dart_with_core` is the single
Dart demo: there is no higher-level facade to run. The model files used by the
demos are present in this checkout under `core/local/models/` (`cls/`, `det/`,
`rec/`); published releases ship them once in `kylinocr-<ver>-data-any.tar.gz`.

---

## 5. Package for release

```bash
python3 scripts/build.py package --platform <platform>
```

Packaged assets land in `build/dist/` and are renamed by asset name: `kylinocr-<version>-<platform>` for the native core, `kylinocr-<version>-dart-any` and `kylinocr-<version>-python-any` for the wrappers. Publishing (`scripts/build.py publish`) is the only step that touches the network and is not needed for local verification.

---

## Platform notes

- **Producible slugs:** `darwin-arm64`, `darwin-x64`, `ios-arm64`, `android-arm64`, `windows-x64`, `linux-x64`, `ohos-arm64`.
- **Python command name:** the examples use `python3`. On Windows, substitute `python` or `py -3` if `python3` is not on `PATH`.
- **C++ demo (macOS/Linux):** from `examples/core_only_cpp/`, compile with `g++ main.cpp -o cls_demo -I../../build/<platform>/release/stage/include/kylin/cls -I../../build/<platform>/release/stage/include/kylin/ocr -L../../build/<platform>/release/stage/lib -lkylin_ocr -lkylin_cls`, then run `./cls_demo <path-to-raw-rgb> [<cls-model.onnx>]`.
- **C++ demo (Windows):** the repo documents no MSVC variant. Use an equivalent MSVC invocation (`cl`, `/I`, `/LIBPATH:`) against `build/<platform>/release/stage/`, copy the staged DLLs from `lib/` beside the produced `.exe`, and run it directly. Never use `PATH` to locate the module.
- **Runtime library lookup (macOS/Linux):** link the C++ demo with `-Wl,-rpath,$PWD/../../build/<platform>/release/stage/lib`; the published stage already carries its private dependencies with `@loader_path` (macOS) or `$ORIGIN` (Linux), so no loader-path environment variable is needed.
- **Mobile cores:** `ios-arm64` needs Xcode, `android-arm64` needs the NDK, and `ohos-arm64` needs the HarmonyOS SDK.

---

## Key notes

- **No client, no server, no ports.** KylinOCR exposes a C ABI and language bindings; there is nothing to listen on, and no server URL to configure.
- **Fail-closed by design.** If the native core is missing, the SDK errors — it must never fall back to a pure-Dart/Python reimplementation.
- **Exact ONNX Runtime version is not specified by this repo.** Any version that provides the expected headers and libraries will satisfy the CMake lookup, but only the provisioned toolchain is verified.
- **Cross-compilation:** a missing mobile toolchain is fatal under `--strict`; its availability is not verifiable from the repo alone.
