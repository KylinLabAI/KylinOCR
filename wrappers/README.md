# wrappers/

Thin per-language packages. Each wrapper only marshals native types and bridges
lifecycle — it contains **no OCR logic** (kylin-sdk-architecture.md "zero business
logic" iron rule). All computation lives in `core/local` (C ABI).

## Bindings

| Language | Path | Status | Notes |
|----------|------|--------|-------|
| Dart | `dart/` | ✅ real · published | FFI over `libkylin_ocr`/`libkylin_cls`/`libkylin_det`/`libkylin_rec`. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. det/rec bindings were added in Phase 1 and are exercised by `samples/sampleMacDartTest` through the real E2E harness (15 wrapper cases green on `windows-x64`, incl. C13 cross-language agreement and C14 missing-core). FFI glue only — engine selection, providers and model profiles are NOT in this package (TODO-013). Ships as the published `dart-any` asset (`--lang dart`). |
| Python | `python/` | ✅ real · published | Pure-Python `ctypes` binding over `libkylin_ocr`/`libkylin_cls`/`libkylin_det`/`libkylin_rec`. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. det/rec bindings were added in Phase 1 and are exercised by `samples/sampleMacPythonTest` through the real E2E harness (15 wrapper cases green on `windows-x64`, incl. C13 cross-language agreement and C14 missing-core). Ships as the published `python-any` asset (`--lang python`); consumers install the per-platform core asset into the app-owned package layout and the binding resolves it without a module-location env var. |
| Swift | `swift/` | ✅ real · published | SwiftPM package; `dlopen` FFI over the staged native lib. The C ABI surface is declared through the **`CKylinOCR` clang module** (`Sources/CKylinOCR/module.modulemap` over the 5 public C headers): those headers are a **staged artifact, not wrapper-owned source** — `build.py` copies them from `core/local/**/include` when assembling the package (`SWIFT_MODULE_HEADER_SOURCES` in `scripts/build.py`; a map↔module-map drift fails the assembly), so the binding reads every struct layout/offset from the module (`MemoryLayout` queries — **no hand-written offsets**), while the per-symbol dlsym call forms are transcribed once in `@convention(c)` form (a clang-module C function imports as a thick 16-byte value; only a `@convention(c)` type can accept a thin `dlsym` pointer) and the 25-symbol export set / ABI v1 is pinned from the core side by `test/scripts/test_abi_contract.py` + the e2e C19 case. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors and the ABI contract surface (`abiVersionValue`/`resetLastError()`). **Ships as the published `swift-any` SOURCE package (`--lang swift`, P5-D)**: the staged SwiftPM tree only — models are owned once by the `-data-any` package, validated with `swift package dump-package` (manifest parse — no Apple SDK needed). Compiled only on Apple hosts: this Windows agent carries Swift 6.4.2 and the manifest parses, but `swift build` stops in the host SDK (`x86intrin.h` missing), so the macOS CI row's `samples/sampleMacSwiftTest` remains the first real compile gate. |
| Java | `java/` | ✅ real · published | JVM Panama FFI (`java.lang.foreign`); no JNI bridge to compile. Kotlin consumes the same module. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. Struct offsets are derived from `MemoryLayout` (Phase 1) with a load-time ABI-size assertion. **Ships as the published `java-any` COMPILED jar (`--lang java`, P5-D)** — `javac --release 22` + `jar`, no Maven (the `pom.xml` stays the consumer's metadata; the macOS lane provisions JDK 22 but has no `mvn`). The wrapper uses the FINAL Panama API, so JDK 22 is mandatory: a JDK 21 `javac` is reported by `java_release_problem()` and SKIPS (fatal under `--strict`), never replaced by a source stand-in. Measured on `windows-x64` 2026-11-08 with JDK 22 provisioned at `C:\Users\kylin\dev-tools\jdk-22`; `samples/sampleMacJavaTest` is the runtime compile gate on the macOS CI row. |
| Kotlin (Android) | `kotlin/` | ✅ real · published | Android JNI library (`libkylin_ocr_jni.so`) + Kotlin facade over the C ABI. `java.lang.foreign` does **not** exist on Android, so this is a separate binding, not the Java module: 17 JNI entry points (cls/det/rec/ocr create/destroy/lastError + classify/detect/recognize + `rotate180`), raw-RGB `ByteArray` marshalling (no `jnigraphics`), `AutoCloseable` handles. **Ships as the published `kotlin-android-arm64` AAR (`--lang kotlin`, TODO-006)** — one of the two documented platform-bound embedding forms (Android loads native code from the APK's jniLibs, so a thin `-any` form cannot deliver it; `_assert_thin` never inspects it): gradle `assembleRelease` with `-DANDROID_STL=c++_shared` (bridge and staged core share ONE libc++) stages manifest + `classes.jar` + `jni/arm64-v8a/{libkylin_ocr_jni.so, libc++_shared.so}`, and the `package` step restages it as the store asset with the staged core + ONNX Runtime + KylinMask `.so` merged in (never models — model paths are API inputs; models are upstream choices, not build-time payloads). Built where the lane actually has the Android toolchain (`.woodpecker/release-macos.yaml` + the GitHub android row, `langs: cpp,kotlin`); the device sample cell (`samples/sampleAndroidKotlinTest`, `.woodpecker/ci-android.yaml`, `MOBILE_E2E=1`) stays E2E-gated. Offline contract: `test/scripts/test_mobile_package.py`. |
| ArkTS (HarmonyOS NEXT) | `../core/native/ohos` | ✅ real · published | NAPI binding for OpenHarmony — four bridges built DIRECTLY by CMake (`build.py --lang arkts` over the OHOS NDK; **no hvigor/ohpm module build** — those stay the device sample's tools). Each bridge exposes its module split (cls / det / rec / combined ocr + `rotate180`) under the names the `.d.ts` imports (`libcls_napi.so` … — no `kylin_` prefix). **Ships as the published `arkts-ohos-arm64` HAR (TODO-006)** — the second platform-bound embedding form (a HAP loads native code only from its own package; `_assert_thin` never inspects it; models are API inputs): the `package` step tars `oh-package.json5` (version rewritten at pack time) + `src/main/cpp/index.d.ts` + `libs/arm64-v8a/{4 bridges, libonnxruntime.so, libkylinmask.so}` — each bridge compiles its core slice directly INTO the `.so` (per the NAPI CMake), so the HAR loads only the NAPI module names + its deps, no separate core slice. Produced where the OHOS SDK lives (`.woodpecker/release-windows.yaml` + the GitHub ohos row, `langs: cpp,arkts`); the device sample cell (`samples/sampleOhosArktsTest`, `.woodpecker/ci-ohos.yaml`, `MOBILE_E2E=1`) stays E2E-gated. Offline contract: `test/scripts/test_mobile_package.py`. |
| Rust | `rust/` | ✅ real · published | Two-crate workspace: `kylin-ocr-sys` (raw FFI, built as `rlib` + `staticlib` so iOS can link the static slice) and `kylin-ocr` (safe API — `Library::load(dir)`, `Cls`/`Det`/`Rec`/`Ocr` with `Drop`, `Block { box_, text, confidence }`, `Result<_, Error>`). Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. Exercised by `samples/sampleWinRustTest`. **Registered as an E2E cell (P5-E, plan §7) on the GitHub release rows for `windows-x64`, `linux-x64` and `darwin-arm64`** (`--e2e-langs cpp,go,node,rust`, or `cpp,node,rust` on darwin-arm64); plan §6.1 has no rust on `darwin-x64`, and no Woodpecker lane claims it (the Windows agents carry cargo but none of their lanes runs the rust E2E sample, and the Intel macOS agent carries no cargo). R-16 was root-caused on `windows-x64` 2026-11-08: the sample loaded and dropped a fresh `Library` per case, which unloaded ONNX Runtime, so each case's first engine creation repaid ORT's ~20 s process-global initialization — the per-call path and inference itself were fine. Holding one process-wide handle (C01 still performs its own load) takes the 13-case inventory from 471.3 s to 231.8 s, all 13 passing — faster than the `cpp` cell's 385.4 s for 14 cases, not the ~200× the per-case-process measurement implied. Ships as the published `rust-any` asset (`--lang rust`). |
| Go | `go/` | ✅ real · published | `cgo` over a generated `loader.c` that resolves the 17 symbols once and exposes four `kylin_go_*` entry sets; `loader.go` is the Go API, `dll_windows.go`/`dll_other.go` hold the loader split. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. Exercised by `samples/sampleWinGoTest`. **Registered as an E2E cell (P5-C, plan §7) on the GitHub release rows for `windows-x64`, `linux-x64` and `darwin-x64` (`--e2e-langs cpp,go,node,rust` on windows-x64/linux-x64, `cpp,go,node` on darwin-x64)**; measured on `windows-x64` 2026-11-08: 15 pass / 0 fail / 3 n/a in ~7 min 39 s — the cell is genuinely green but far slower than the `cpp` cell; that per-case cost was not re-profiled in P5-E (R-16's root cause was the rust sample's per-case handle lifetime, not the binding boundary). No Woodpecker lane claims it: those agents cannot link `cgo` (the Windows agent has MSVC but no gcc/clang; the Intel macOS agent carries no Go). Ships as the published `go-any` asset (`--lang go`). Requires `CGO_ENABLED=1` and a C compiler. |
| Node (JS/TS) | `node/` | ✅ real · published | `koffi` FFI (no native addon to compile). Structs are declared from the ABI with `text: 'uint8_t[1024]'` sliced by the authoritative `text_len`, so truncation matches Python/Dart exactly; `koffi.alloc`/`decode`/`free` carry the caller-allocated output buffers. Exposes cls + det + rec + combined ocr + `rotate180`, plus per-module last-error accessors. Exercised by `samples/sampleWinNodeTest`. **Registered as an E2E cell (P5-C, plan §7) on the GitHub release rows for `windows-x64`, `linux-x64`, `darwin-x64` and `darwin-arm64` (`--e2e-langs cpp,go,node,rust` on windows-x64/linux-x64, `cpp,go,node` on darwin-x64, `cpp,node,rust` on darwin-arm64)**; measured on `windows-x64` 2026-11-08: 15 pass / 0 fail / 0 skip / 3 n/a in ~8 min 31 s for the whole `cpp,node` gate (vs the `cpp` cell's ~2 s) — genuinely green but still in its own per-case cost regime (P5-E root-caused R-16 to the rust sample's handle lifetime; `node`'s cost was not re-profiled). No Woodpecker lane claims it: the Windows agent resolves DevEco's Node 18 while npm 11 refuses node < 20, and the Intel macOS agent carries no node/npm. The release gate installs `koffi` into `wrappers/node/node_modules`; locally run `npm install --prefix wrappers/node koffi`. No `NODE_PATH` is exported. Ships as the `ts-any` asset (`--lang node`; `ts-any` is the store slot for the architecture's `node (JS/TS)` language token). |
| JS-lite (WASM) | `js-lite/` | ✅ real · declared · **core blocked** | `js-lite` binding over a `wasm32` Emscripten build of the same C ABI: `loadLibrary(dir)` instantiates `kylin_ocr.js`/`kylin_ocr.wasm` (`-sMODULARIZE=1`, `EXPORTED_FUNCTIONS` = the 17 `kylin_*` symbols plus `_malloc`/`_free`, `EXPORTED_RUNTIME_METHODS` = `ccall,cwrap,UTF8ToString`), then `cwrap`s every symbol. Each export is validated at load time — `cwrap` is lazy, so without that check a misbuilt core would only fail mid-recognition (it raises `KYLIN_WASM_SYMBOL_MISSING` instead). Model/dictionary paths are uploaded into the Emscripten MEMFS before `kylin_*_create`, so no host path ever reaches the core. `KylinOcrResult` is decoded by `text_len` (never a NUL scan); only `kylin_rec_recognize` NUL-scans, because its header has no length out-parameter. **A missing `.wasm` is a hard `KYLIN_WASM_MISSING` error — there is deliberately no JS fallback (C14).** Exercised by `samples/sampleWebJsLiteTest` (13 required cases, uniform CLI; `--lib-dir` = the wasm stage), but **cannot run end to end yet**: no `wasm32` core exists (plan R-10 — the ORT + KylinMask link has no wasm32 slice available here, and no Emscripten toolchain is provisioned). Layout/marshalling/error behaviour is pinned by `test/scripts/test_js_lite_binding.py` (14 test cases). **Declared as `--lang js-lite` (P4.2b): it owns the `wasm-any` slot** (`JS_LITE_STORE_TOKEN = "wasm"`) and would stage `kylinocr-<v>-wasm-any.tar.gz` (binding + `wasm/` core) from a prebuilt core named by `KYLIN_WASM_CORE_DIR`. Until that core lands the slot is recorded in `BLOCKED_RELEASE_SLOTS`: `build` prints `skip [js-lite]: … BLOCKED, not simulated` (fatal under `--strict`), nothing is staged, and `.woodpecker/ci-wasm.yaml` stays unscheduled. **P5-C cell state: BLOCKED, registered, never green.** Measured on `windows-x64` 2026-11-08 with `KYLIN_WASM_CORE_DIR` unset: `build --lang js-lite --platform any --strict` exits 1 with "no wasm32 core staged … BLOCKED, not simulated" and stages nothing; `test --lang js-lite` (no `--strict`) exits 0 after the structural `node --check` tier only; `test --lang js-lite --strict`, and any `--e2e-langs js-lite --strict`, exits 1 at the E2E gate; the sample run against an existing-but-empty `--lib-dir` exits 2 with the blocker text and writes no report. No GitHub release row and no Woodpecker lane claims the cell (`test/scripts/test_ci_lanes.py` pins this), and `wasm32` is absent from `PRODUCIBLE_MATRIX` — this is a recorded blocker, not a simulated pass. Browser variant deferred with it. |
| ~~objc~~ | — | ❌ removed | **Removed** — the SSoT 9-language set uses **Swift** for Apple platforms, not ObjC. The `wrappers/objc/` directory has been deleted; do not recreate it. |

No SSoT language is now missing a wrapper directory: `js-lite` exists at
`wrappers/js-lite` and is a declared `--lang` value; only its `wasm32` core is
blocked (plan R-10), recorded in `BLOCKED_RELEASE_SLOTS` rather than left as a
silent gap.
`kotlin` now has **two** consumptions: the JVM module under `wrappers/java` (desktop)
and the Android JNI binding under `wrappers/kotlin` (on-device) — they share the
same C ABI but not the same FFI mechanism. The ArkTS binding lives one directory
up (`core/native/ohos` — it is a native NAPI module, not a source wrapper), and is
listed above for a complete language↔home map.
When a language is added, register it
in `scripts/build.py` `LANGS` + `LANG_TOOL_PROBES` and add a `run_step` branch —
never inline build commands into CI YAML. If one is added source-only instead, it
needs a `UNDELIVERABLE_LANGS` entry or the coverage gate fails the build.
(Wrapper manifests are deliberately **not** listed in `EXTRA_VERSION_MANIFESTS`: this
repo's release version comes from the root `VERSION`, see the version
source-of-truth note in `scripts/README.md`.) "Registered" is what makes a language a
**deliverable**: `LANGS` is the set the CI `--lang` union must cover, and every
registered binding stages a real asset under its own store slot — either the
platform-independent `<language>-any` form or a platform-bound composite
`<language>-<platform>` (`kotlin-android-arm64`, `arkts-ohos-arm64` — the one
documented embedding exception, TODO-006). Since P5-D no binding is in the
"undeliverable" position any more — `UNDELIVERABLE_LANGS` stays empty.

> **That decision is machine-enforced, not just written down.** Every binding in this
> tree must be either declared in `scripts/build.py` `LANGS` (with a `run_step()` branch)
> or recorded in `UNDELIVERABLE_LANGS` with the reason it ships nothing —
> `check_binding_coverage()` runs on every `build` / `test` / `package` / `publish` and
> **fails** on a binding that is neither, **including a directory that carries source but
> no manifest file** (an Objective-C `wrappers/objc/` of `.h`/`.m` is exactly that case,
> which is why it could be added back unnoticed). A stub holding only `README.md` is not
> a binding and is ignored.

### Consuming the Python package

`--lang python` stages `kylinocr-<version>-python-any.tar.gz` containing `kylin_ocr/`
and `pyproject.toml`. **Unpack it** into your project — do not `pip install` the
tarball: `[tool.setuptools] packages = ["kylin_ocr"]` installs only the module and
would silently drop anything outside it. Then:

1. fetch a per-platform core asset `kylinocr-<version>-<os>-<arch>.tar.gz` and
   unpack it into the app-owned `<version>/lib/<os>-<arch>/` directory (the
   platform-addressed layout from `PackageConfig` §6.2) — for example
   `lib/darwin-arm64/`. The binding resolves that directory relative to the
   package; no `KYLIN_OCR_LIB_DIR` export is needed;
2. fetch `kylinocr-<version>-data-any.tar.gz` when you need the bundled ONNX models —
   they have exactly ONE owner, that data package (`models/`), and are no longer
   duplicated into the language package;
3. `import kylin_ocr`.

The libs load lazily, so `import kylin_ocr` itself never needs step 1 — only the first API call does.

> **Known gap — in the native core asset, not in this binding.** Steps 1-3 are the right procedure,
> but today the `darwin-x64` core tarball cannot load on any machine: `libkylin_ocr.dylib` references
> `@rpath/libkylin_det.dylib` with **no `LC_RPATH` at all**, a hardcoded *build-machine* path to
> `libkylinmask.dylib`, and a Homebrew `/usr/local/opt/onnxruntime/...` path — and the tarball ships
> only `libkylin_{ocr,cls,det,rec}.dylib`. This is a link/packaging defect of the core deliverable
> (see `docs/engineering/binary-distribution.md`), deliberately not papered over here.

## The Dart wrapper is FFI glue only

`wrappers/dart` performs **type conversion, handle lifecycle and error mapping**
and nothing else. It deliberately carries **no** engine selection or fallback
chain, **no** system/cloud provider, and **no** model profile, prompt building or
vendor response parsing. Those are application concerns — or, when they are
language-agnostic, core concerns. The earlier `OcrEngine` facade and the
higher-level Dart demo were removed (TODO-013) together with the MethodChannel
plugin: a higher-level engine surface in one language wrapper is exactly the
kind of per-language divergence the thin rule exists to prevent.

A missing native core is a **hard error** in every binding; it is never a cue to
implement OCR in the wrapper's language.

The one piece of image processing that *used* to live in the wrapper —
180° rotation after cls — was **moved into the core**
(`kylin_image_rotate180` in `core/local/OCR/PaddleOCR/.../kylin_ocr.h`).
Wrappers must call it instead of reimplementing rotation.

## Native cores are cross-built centrally; wrapper code is compiled per-consumer

The OCR **core itself** (everything under `core/local`) is compiled in exactly
one place — `scripts/build.py` — from the shared source (see
`core/local/README.md`, P0-3):

- The desktop/mobile-HOST cores (darwin/linux/windows) install into `stage/`
  and are published as the per-platform `<os>-<arch>` tarballs.
- The DEVICE cores are cross-built the same way and reach consumers through
  their asset form: the iOS XCFramework (static archives), the Android AAR and
  the OHOS HAR (platform-bound `.so` bundles, TODO-006) — plus the
  `<target>` core tarballs (`android-arm64` / `ohos-arm64`) other consumers
  (e.g. the Dart FFI wrapper) resolve.
- What consumers DO compile is their small native bridge: the sample Android
  app builds `libkylin_ocr_jni.so` in-gradle, and the device-gated OHOS sample
  compiles the SAME `core/native/ohos` CMake with hvigor — `--lang kotlin` /
  `--lang arkts` run those bridge builds centrally for the store assets, with
  the same CMake inputs. Every one of them links/stages the PREBUILT core
  (`-Pkylin.core.dir`, staged jniLibs); no wrapper toolchain ever rebuilds
  OCR math.
