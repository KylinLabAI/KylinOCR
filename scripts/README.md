# kylinocr in-repo build script

The **single build entry point** shared by local + CI. The command an engineer runs locally is exactly what the CI runner runs
(ScriptContract §0 / §2; Engine §4.1).

Recommended path: `scripts/build.py`.

## Subcommands (ScriptContract §2; missing any of the six required is non-compliant — only `deps` is optional)

| Call | Purpose | Network |
|------|---------|:---:|
| `python3 scripts/build.py build --platform <p> --version <v> [--lang …] [--allow-cross] [--strict]` | build; artifacts land in `build/<p>/<c>/` | No |
| `python3 scripts/build.py test [--platform <p>] [--lang …] [--e2e-langs …] [--allow-cross] [--strict]` | per-language smoke + cross-language conformance | No |
| `python3 scripts/build.py clean[:artifact\|:obj\|:cache\|:all]` | graded cleanup | No |
| `python3 scripts/build.py package --platform <p> --version <v> [--allow-cross]` | collect + rename by asset name, land in `build/dist/` | No |
| `python3 scripts/build.py publish …` | build + publish to KylinArtifacts (the only step that necessarily touches the network) | Yes |
| `python3 scripts/build.py deps [--force-install\|--skip-install] [--strict]` | lock-verified dependency restore; ready trees skip before KyArt/Git | Only when unready |

> `dev` is the `sdk` form: it builds the engine (`cargo build` under
> `build/<platform>/debug/obj`) and ends at the staged artifact banner; `launch` is
> `None` because this library ships no runnable example.

## Parameters (ScriptContract §3)

| Parameter | Rule | Anchor |
|-----------|------|--------|
| `--lang` | language subset; full value set: ScriptContract §3.1; the value → asset-token mapping is tabulated under [`--lang` → asset token](#--lang--asset-token) below (authority: `app-release-build-script-creator/references/lang-token-map.md`) | §3.1 |
| `--config` | build config name (`debug` / `release` / `relwithdebinfo` / `minsizerel` / `asan` / `tsan`), default `release`. `asan` builds the cpp core (and its sample) with AddressSanitizer for the C10/C12 evidence; `tsan` builds the same pair with ThreadSanitizer and is **Linux-only by construction** — MSVC ships no TSan runtime and Apple arm64 is unsupported, so the script fails closed on every other target instead of producing an uninstrumented green build. The instrumented run is the `linux-x64` row of `ci.yml`, over its own `build/<platform>/tsan` tree so nothing instrumented reaches the publish path. **An option of the subcommand, not a sixth top-level parameter** — the contract is exactly five, and a genuine extra belongs to the subcommand it serves. Pass it AFTER the subcommand (`build.py build --config debug`), which also keeps the `clean:<level>` spelling working | OutputFolder §3.3 |
| `--platform` | `any` or `<os>-<arch>`; **must be explicitly pinned**; anything outside the set errors directly, no silent downgrade. The whole validator (slug set → host capability matrix → this repo's producible set) runs on `build` / `test` / `package` / `clean`, and on the `publish` fallback path; only the already-populated-`build/dist/` publish path skips it, because there every asset is addressed by its own filename | §3.2 |
| `--version` | CI passes an exact v-prefixed version, strictly consistent with the source tag; when omitted, read the repo package manifest (a `dev` fallback is an anti-pattern) | §3.3 |
| `--strict` | **required for CI**: missing toolchain = fatal; also makes the tag == manifest gate fatal; local best-effort (prints `skip [lang]`) | §3.4 |
| `--e2e-langs` | `test` only: comma-separated sample languages for the cross-language E2E gate (`cpp,python,dart,rust,go,node,js-lite,java,swift,kotlin,arkts`); default = the selected `--lang` values that have a sample. It exists because `java` / `swift` (deliverable since P5-D, but whose COMPILE gate is still their sample) and `kotlin` / `arkts` (platform-bound assets whose device samples the `--lang` build path does not compile) owe a sample that the `--lang` path never exercises. Selecting `js-lite` on a DESKTOP platform whose `KYLIN_WASM_CORE_DIR` is unset or unusable reports the blocked deliverable (fatal under `--strict`), not a broken binding; on `--platform any` no sample runs at all, for any language. A device sample is run by its own `samples/<dir>/run.sh build\|test`, and its pulled capture is graded by `test/e2e/run_e2e.py --report <capture>` (see below). It never changes what `build` / `package` / `publish` produce | §3.1 |
| `--allow-cross` | opens a non-host-native target inside the Engine §3 capability matrix, **and** only where this repo has actually implemented that target (`PRODUCIBLE_MATRIX`) — a matrix target with no matching toolchain in `run_step()` fails at argument time instead of producing a mislabeled asset. It applies wherever `--platform` is resolved: `build`, `test`, `package` and `clean` (all four call the same validator; `clean` passes `allow_cross=True` unconditionally). **Never required for `--platform any`** (host-independent, nothing to cross-compile). On `publish` it is accepted but unnecessary **when `build/dist/` is already populated**: that path addresses each staged asset by its own filename and never re-validates the platform against the host matrix. On the fallback path (`build/dist/` empty → `publish` calls `build` + `package`) the validator does run, so the flag behaves exactly as it does for those subcommands | §3.2 |

#### `--lang` → asset token

Authority: `app-release-build-script-creator/references/lang-token-map.md` (ScriptContract §3.1).
Only the values this repo actually declares appear here; registering a new value or token happens
in that map first, never here — a synonym token splits the store slot namespace.

| `--lang` | Declared / staged | Asset token in the store slot | What it produces |
|----------|-------------------|------------------------------|------------------|
| `cpp` | yes | *(none — the native core)* | `kylinocr-<v>-<os>-<arch>.tar.gz`, the per-platform **core slice** |
| `dart` | yes | `dart` | `kylinocr-<v>-dart-any.tar.gz`, a thin `-any` wrapper |
| `python` | yes | `python` | `kylinocr-<v>-python-any.tar.gz`, a thin `-any` wrapper |
| `rust` | yes | `rust` | `kylinocr-<v>-rust-any.tar.gz`, a thin `-any` wrapper |
| `go` | yes | `go` | `kylinocr-<v>-go-any.tar.gz`, a thin `-any` wrapper |
| `node` | yes | `ts` | `kylinocr-<v>-ts-any.tar.gz` — the `node (JS/TS)` binding's registered store token is `ts` |
| `js-lite` | yes | `wasm` | `kylinocr-<v>-wasm-any.tar.gz` — **BLOCKED**: declared, but no `wasm32` core exists to package (plan R-10). Recorded in `BLOCKED_RELEASE_SLOTS`, never simulated — see "Blocked deliverables" below |
| `swift` | yes | `swift` | `kylinocr-<v>-swift-any.tar.gz`, the thin SwiftPM **source** package (P5-D) |
| `java` | yes | `java` | `kylinocr-<v>-java-any.jar`, the thin **compiled** jar (`javac --release 22`, final Panama API; P5-D) |
| `kotlin` | yes | `kotlin` | `kylinocr-<v>-kotlin-android-arm64.aar`, the **platform-bound** Android AAR (gradle wrapper AAR + core/ORT/KylinMask jniLibs; TODO-006). Builds only for `--platform android-arm64`; `wrappers/kotlin` is pinned to `kotlin` by `BINDING_DIR_LANGS` |
| `arkts` | yes | `arkts` | `kylinocr-<v>-arkts-ohos-arm64.tar.gz`, the **platform-bound** OHOS HAR module tree (`oh-package.json5` + `src/main/cpp/index.d.ts` + `libs/arm64-v8a` NAPI bridges/ORT/KylinMask; TODO-006). Builds only for `--platform ohos-arm64` |

`cpp` emits no `<language>` segment, so its slot is the bare `<os>-<arch>`; a wrapper's slot is the
**composite** `<language>-<platform>`. Every registered token is a legal store slot — nothing is
rewritten to a synonym, and an inexpressible one would be a loud recorded decision, never a silent
fallback. `js-lite` is the live example: the hyphenated spelling cannot be a `<language>` segment,
so the registered token is `wasm` (`JS_LITE_STORE_TOKEN`), and the slot is `wasm-any`.

#### Blocked deliverables (`BLOCKED_RELEASE_SLOTS`)

A *declared* language can still be *blocked*: `js-lite` is in `LANGS` (it owns `wasm-any`), but
**no builder in this repo produces the wasm32 core it wraps** — `core/local` links ONNX Runtime's
C API and KylinMask and neither has a wasm32 slice available here, and no Emscripten toolchain is
provisioned (plan R-10). `wasm32` is likewise absent from `PRODUCIBLE_MATRIX`, so
`build --platform wasm32` is **rejected at argument time** with that reason.

The state is recorded, never simulated, in three enforcing places:

| Where | Behaviour |
|---|---|
| `BLOCKED_RELEASE_SLOTS` | the slot is declared in `EXPECTED_RELEASE_SLOTS` but **subtracted** from the publish-completeness requirement, so an honest release is still publishable. Each publish logs the blocked slot and its reason |
| `_assert_release_completeness()` | a blocked slot that actually **shows up** is **fatal in every mode** — nobody can build it, so its presence can only be a simulated (placeholder/stub `.wasm`) asset |
| `run_step()` / `wasm_core_problem()` | without a *usable* staged core (a prebuilt directory named by `KYLIN_WASM_CORE_DIR`, holding a non-empty `kylin_ocr.js` and a `kylin_ocr.wasm` that is a version-1 wasm image with at least one byte after its 8-byte header) the build prints `skip [js-lite]: … BLOCKED, not simulated` locally and **fails under `--strict`**; nothing is written to `build/*/pkg`. Presence alone is not enough — an empty, magic-less or header-only file is rejected as a placeholder (structural check only; authenticity is enforced by the publish gate) |

`windows-arm64` and `linux-arm64` are blocked for a different reason: the **platform** is
fully registered — a valid capability slug, a legal asset name, and a publish slot in
`EXPECTED_RELEASE_SLOTS` — but this repo has no aarch64 desktop **producer**. `core/local`
links ONNX Runtime's C API and KylinMask, and neither dependency nor the CMake toolchain
has an aarch64 desktop slice provisioned here. Both slots are therefore recorded in
`BLOCKED_RELEASE_SLOTS` and kept **out of** `PRODUCIBLE_MATRIX`: adding a slug there
without the toolchain would silently build an x64 core under an arm64 name, so on a host
whose capability envelope admits it (`HOST_MATRIX`), `build --platform windows-arm64`
(or `linux-arm64`) is rejected at argument time with that reason instead of producing a
mislabeled artifact. A host outside the envelope fails one check earlier, with the
matrix message.

The blocking set is a temporary record, not a permanent exemption: deleting a `BLOCKED_RELEASE_SLOTS`
entry is only correct together with actually producing the asset. The CI row for the wasm32 builder
(`.woodpecker/ci-wasm.yaml`) is registered but **unscheduled** (`when.evaluate: 'false'`, so not even
`manual` creates a pipeline) for the same reason; once scheduled, it fails at the `--platform wasm32`
gate rather than building anything. No arm64 desktop CI row is registered at all — there is nothing to
schedule until an aarch64 producer exists, and a scheduled row could only fail at the same argument gate.

#### Binding coverage (the record, enforced)

A binding in `wrappers/` that stages no asset reaches **no consumer** — nothing in
KylinArtifacts, and `kyart pull --product kylinocr --platform <lang>-any` finds nothing.
That was a legitimate state for `swift` / `java` until plan §7 P5-D (both were consumed
from source), but left as prose it is invisible to every gate, so a new wrapper directory
would ship unnoticed while CI stayed green.

So the decision is machine-readable, not just written down:

| Constant / function | Role |
|---|---|
| `LANGS` | bindings this repo **delivers** — each has a `run_step()` branch and a store slot |
| `UNDELIVERABLE_LANGS` | `{lang: reason}` for bindings that exist but ship nothing |
| `LANG_MARKERS` / `BINDING_SCOPE` / `WRAPPER_ONLY_ROOTS` | which file reveals a language, which directories hold bindings, and which of those hold exactly one per child |
| `BINDING_DIR_LANGS` | binding **directories** pinned to their own token when their manifest name is shared with another language — `wrappers/js-lite` presents `package.json`, which maps to `node`, so without the pin the WASM binding would be credited to the delivered `node` language |
| `check_binding_coverage()` | runs on every `build` / `test` / `package` / `publish`; **fails** when a binding is in neither set |

To add a binding: implement its `run_step()` packaging, declare it in `LANGS`, and add it
to the CI `--lang` union — **unless the deliverable is blocked**, in which case it is
declared AND recorded in `BLOCKED_RELEASE_SLOTS` and the CI row stays unscheduled until
its producer exists (`js-lite` / `wasm-any` today; see "Blocked deliverables" above). To
keep one source-only: leave it out of `LANGS` and record the reason in
`UNDELIVERABLE_LANGS`. There is no fourth option — the gate or the publish contract fails.

The gate has **two failure classes**, because *"invisible to the gate"* was itself the original bug:

| severity | class | example | why a marker-only scan misses it |
|---|---|---|---|
| **fails** | a language in neither set | a new `wrappers/golang/go.mod` | — (a marker lookup finds it) |
| **fails** | a binding with **no marker at all** | `wrappers/objc/{include,src}/*.h` | there is no language token to key on, so no marker lookup can ever find it |
| warns | two directories claim one recorded language | a second `wrappers/*/Package.swift` | keying the result by token alone would collapse the second behind the first |
| warns | a stale `UNDELIVERABLE_LANGS` entry | a wrapper that was deleted | bookkeeping, not a missing deliverable |
| warns | a language in **both** sets | a declared binding that kept its source-only record | the record contradicts the declaration |

The two failures are the red line: a binding that exists and ships nothing. The two
warnings are reported loudly but do not fail, because they are not that.

Detection of **markers** is deliberately shallow: the repo root plus the **direct
children** of `wrappers/` and `core/`. A recursive marker walk would sweep up files that
are not bindings — `test/core/runners/windows/test_runner.csproj` (a test runner),
`wrappers/kotlin/src/main/cpp/CMakeLists.txt` (a wrapper's nested native project) and
`core/native/ohos/**` (a per-consumer platform project). A gate that reports false
obligations gets deleted, so that scope stays tight. The **source** probe behind the
markerless rule is the opposite and is deliberately **recursive**, because a manifest-less
binding keeps its source in subdirectories (`include/`, `src/`) rather than in the wrapper
root — and it only ever runs on a marker-less `wrappers/` child, so the two rules cannot
contradict each other. A stub holding only `README.md` + `.gitkeep` is not a binding;
`core/` children are modules of the one native-core binding, so the markerless rule skips
them (they are still marker-scanned — that is exactly how `cpp` is found at
`core/local/CMakeLists.txt`).

One consequence worth knowing: because the repo root is in scope, a root-level
tooling-only `package.json` (lint / format / devDependencies, no shipped binding) reads as
a `node` binding and **fails** the gate. That is deliberate — this repo owes a `-any` asset
for anything the root manifest implies — so such a manifest must be accounted for in
`UNDELIVERABLE_LANGS` rather than left to trip every build.
`test/scripts/test_binding_coverage.py` pins all of the above and runs at the end of
`build.py test`, so every CI `test` invocation exercises the gate that guards the release.

#### `--version` manifest resolution (ScriptContract §3.3)

With `--version` omitted the script probes the repo's **own** package manifests in this order and
takes the first compliant, `v`-normalized hit — `kylinartifacts.json`, `package.json`, `Cargo.toml`,
`pyproject.toml`, `pubspec.yaml`, `build.gradle(.kts)`, `pom.xml`, `*.csproj`.

A repo whose manifest does **not** sit at the repository root (a server under `src/`, a monorepo
member) declares its relative path in `EXTRA_VERSION_MANIFESTS` — otherwise the root-only probe
finds nothing and version resolution dies although the repo does own a manifest, which forces every
caller to pass `--version` by hand and drifts local away from CI (Engine §4.1).

A repo whose version source of truth is a **one-line version file** rather than a language manifest
(a Cargo workspace root that carries no `version` key, for example) is covered by the second probe
tier: `VERSION`, `version.txt`, `<product>.version`, `<product_with_underscores>.version`
(`myproduct` → `myproduct.version` / `my_product.version`). The last resort is the repo's own latest
`v*` git tag (the source tag IS the version, Engine quick-reference), reported with a warning so the
ambiguity stays visible. Nothing available → **hard failure** (never a silent `dev`).

#### Tag == manifest gate (Engine §3 / ScriptContract §3.3)

When `--version` IS supplied (CI always forwards the source tag), the script compares it against
**every** probed manifest: the release core of the tag (`v1.2.0-rc1` → `1.2.0`) must equal the
release core each manifest declares. A mismatch is a **warning** locally and **fatal** under
`--strict` — so CI fails a drifting tag while a developer mid-bump is not blocked. The gate lives in
the script (one implementation for local + CI); CI must NOT inline the **manifest gate** (the
tag ↔ every-manifest comparison) anywhere — a second implementation would drift. A cheap,
clearly-scoped pre-dispatch check of the canonical `VERSION` file alone (as
`.woodpecker/release-verify.yaml` runs before the builder is scheduled) is a permitted duplicate,
not a gate re-implementation.

#### `package` sources (`PACKAGE_SOURCES`, OutputFolder §0)

`package` collects **only** the subdirectories listed in `PACKAGE_SOURCES`. The scaffold default is
`("bin", "lib", "pkg")`; **this repo narrows it to `("pkg",)`** because the deliverable is the
`dart-any` + `python-any` packages plus per-platform native cores, each already a pre-named tarball
in `pkg/` — so the intermediate `.so` / `.dylib` / `.a` left in `lib`/`bin` are NOT published as
assets. A staged file that already carries the canonical asset name (including a `<language>`
segment) is copied **verbatim**; only un-named files are renamed to the App form. `package` output is
`build/dist/` — the single delivery staging root and the input of `publish`.

> `package` **never wipes `build/dist/`** (unlike `build`, which owns and clears its per-target
> dir): staging is additive so a multi-platform or two-phase packaging flow can accumulate one
> version's assets across several `package` calls before a single `publish`. The consequence is
> that STALE same-version files persist locally: before re-packaging a version you have already
> staged, run **`clean:artifact`** (which clears `build/dist/` along with `bin` / `lib` / `pkg` /
> `stage`) or `clean:all` — otherwise `publish` forwards the stale file (it only fails on a
> version mismatch, not on staleness). CI is unaffected: each local-backend workflow runs in a
> fresh workspace.

> **Adopted contract — thin `-any` wrappers, platform-addressed core slices, one owner for
> the models (TODO-012).** The pre-TODO-012 text here recorded a flat/segmented
> `lib/<os>/<arch>/` consumer layout plus per-language model bundles. That conflicted with the
> authoritative layout in `ReleaseAndDistribution/.unify_package_config.md` §6.1–§6.3 and is
> replaced; the surrounding statements in `wrappers/README.md` were stale in the same way.
>
> - A **core slice** (`<product>-<version>-<os>-<arch>.tar.gz`) extracts into `include/` +
>   `lib/<os>-<arch>/` + `LICENSE` / `README.md` / `<product>.json` at the package root. The
>   directory name is the hyphenated STORE slug (`darwin-arm64`, `linux-x64`, `android-arm64`),
>   never `lib/macos/x86_64`. `package_core_slice()` adds that directory while archiving, so the
>   CMake stage stays the flat link input that samples and tests consume and only the published
>   bytes change shape. `test/scripts/test_package_contract.py` pins the layout and feeds the
>   result through the real published-artifact reader in `test/e2e/run_e2e.py`.
> - A **`-any` language asset** ships the wrapper source and never a core lib (enforced by the
>   [thin-wrapper gate](#thin-wrapper-gate--enforced-not-merely-documented)). Consumers
>   materialize the core with `kyart install`, which puts it at `<version>/lib/<os>-<arch>/`; the
>   Dart and Python loaders resolve exactly that directory (with package-relative and
>   app-owned `build/<slug>/<config>/stage/lib` fallbacks). No module-location
>   environment variable is required.
> - The **ONNX models have exactly one owner**: `kylinocr-<version>-data-any.tar.gz`, holding
>   `models/` + the in-package `manifest.json` + `checksums.txt` (a `data` package uses those
>   instead of `<product>.json`, §6.3). They are never copied into a language package —
>   `java-any` keeps taking an explicit model path from the caller. `assemble_data_package()`
>   runs as the `data` language in `run_step()`, so whichever `-any` lane carries
>   `--lang …,data` stages it and the release completeness gate requires the slot.
> - A single asset over **2 GB** is refused by `package` (`assert_asset_size`), which is why model
>   payload is split out at all.

>
> This decision is now **machine-enforced**, not merely written down: the [thin-wrapper
> gate](#thin-wrapper-gate--enforced-not-merely-documented) fails the build if a `-any` wrapper
> ever embeds a core lib, so the two-layer split cannot silently regress into a fat `-any`.

#### `publish` environment (ScriptContract §2.5)

`publish` is the ONLY network step and the ONLY publish endpoint; it attaches `--release-type`
itself (`-rcN` ⇒ `non-official`) so callers never pass it (Engine §4.4). It publishes every
`build/dist/<product>-<version>-*` asset and **derives the store slot itself** — the caller never
supplies a `--platform`; the slot always comes from the asset's own name. Two guarantees now make
that safe rather than merely conventional: every staged asset must resolve to a **DISTINCT** slot
(two assets mapping to one slot overwrite each other and the run still reports success), and an
unmapped staged slug is a **hard failure**. A language
binding is addressed by its **composite** slot
`<language>-<platform>` (`kylinocr-v0.1.0-rc1-dart-any.tar.gz` ⇒ slot `dart-any`,
`kylinocr-v0.1.0-rc2-python-any.tar.gz` ⇒ slot `python-any`), while a native core keeps `<os>-<arch>`
(`…-darwin-x64.tar.gz` ⇒ slot `darwin-x64`). Passing the bare platform
would write every language of one version to the SAME stored asset (the store names the asset from
the slot), silently losing all but the last. The
KylinArtifacts CLI is resolved as `--kylinartifacts-dir` > env `KYLINARTIFACTS_DIR` >
`$KYLIN_OPC_DIR/KylinArtifacts` > an auto-provisioned clone into `build/.cache/kylinartifacts`
(one-off, `KYLINARTIFACTS_VERSION`) — it is **not** a package-manager install. Missing assets, or a CLI
that no anchor can supply (no git and no env), is a **hard failure**: an unfilled publish must never
report green.

#### Thin-wrapper gate — enforced, not merely documented

`package` calls `_assert_thin(staged, strict)` **before** anything is copied into `build/dist/` — a
rejected wrapper left in the delivery root would be picked up by the next `publish`, which
short-circuits on "build/dist already populated" and never re-runs the gate. It **fails closed** when a
`<product>-<version>-<language>-any.<ext>` wrapper embeds a core lib. A **compiled** core library
(`.so` / `.dylib` / `.dll` / `.a`) trips it when it sits under any of:

| Directory shape | Example |
|-----------------|---------|
| hyphenated `lib/`/`native/` + store slug | `lib/darwin-x64/`, `native/windows-x64/` |
| segmented, OS + arch words | `lib/macos/x86_64/`, `native/darwin/arm64/` |
| Android ABI dirs (no OS word) | `jniLibs/arm64-v8a/`, `libs/armeabi-v7a/` |
| arch-only dirs (no OS word) | `lib/x64/`, `native/arm64-v8a/` |

The arch word is matched on its **head**, so `x64`, `x86_64`, `x86`, `arm64`, `arm64-v8a` and
`armeabi-v7a` all qualify — including the on-disk words this repo's loader
actually uses (`macos`, `x86_64`), which differ from the store slugs (`darwin`, `x64`). Matching is
case-insensitive. The **extension** is always required, so a header or a README under the same
directory does not trip it — one behaviour across every spelling.

The gate is **SDK-only by construction**: it inspects only assets carrying a `<language>` segment AND
platform `any`. Per-platform core slices (`<os>-<arch>`) and language-free assets are never inspected.
A wrapper that carries `lib/<os>-<arch>/` is exactly the "fat `-any`" that regresses the two-layer
packaging model and forfeits the dedup / on-demand-pull savings — and it shipped undetected for a full
release cycle when the rule was prose only, which is why the check lives in the script.

#### In-package `<product>.json` (the runtime dependency closure)

Every published asset carries an in-package `kylinocr.json`, written **LAST** by
`write_product_metadata()` so its per-file `sha256` list covers every other staged file (and excludes
itself). Alongside `product` / `version` / `platforms` / `files` it records this repo's **runtime**
dependencies in the requirement-only form `{product, version}`, sourced from the committed
`kylinartifacts.json`.

This is not decorative here: the native core **links** the published KylinMask cdylib, so without it
a consumer declaring only `kylinocr` cannot have `kyart install` resolve the KylinMask closure from
the package. Consumer placement keys (`platform` / `link` / `link_mode`) are the consumer's decision
and deliberately never travel inside the package (PackageConfig §6.6). A package with no runtime
requirement omits the field, so older consumers keep working.

#### Release note → store release body

The store keeps **ONE** release per product+version holding every platform's asset, so its body cannot
be per-asset. `publish` attaches the **annotated tag message of `<version>`** to **every** asset
command as `--notes`. The store refreshes a release body **only** when `--notes` is supplied; without it
the page keeps whatever body it already had, or gets the store's own fixed, platform-independent
fallback (`Binary assets for <product>-v<version>.`) — either way with no changelog.

> **Two note bodies exist, and they are not the same mechanism.** The KylinArtifacts release body is the
> annotated tag message, read by `publish`. The GitHub release body is produced separately by
> `.github/workflows/release.yml` through `gh release create --generate-notes`, which derives GitHub's
> own auto-generated notes rather than the tag message. They can therefore diverge. Unifying them is a
> follow-up, not something this change silently assumes.
>
> The tag must be present in the checkout for the above to resolve: both GitHub Actions publish jobs
> use `fetch-depth: 0` (`git cat-file -t` cannot resolve a tag against a shallow clone). The Woodpecker
> local backend clones the tagged ref, so it works there as-is.

- A **lightweight** tag is rejected (`git cat-file -t` ⇒ `commit`) rather than quietly using the
  commit message as a changelog; "could not read the tag" and "empty message" are reported
  distinctly, since they have different remedies.
- When nothing resolves, the script **warns loudly and still publishes** — the description must never
  be able to block the artifacts — but the fallback is never silent.
- `--notes-file <path>` is the explicit override; a missing or empty file is a **hard failure**,
  raised before anything uploads.
- The note is read as UTF-8 with `errors="replace"` and both `git` calls pin `encoding`/`errors`, so a
  bilingual note cannot raise `UnicodeDecodeError` on an `LC_ALL=C` or cp936 host.
- The note is **never echoed into the log** (it is attached once per asset): the echoed argv carries a
  `<N-byte release note from …>` summary instead.

#### Edition → store slot mapping (`EDITION_SLOT`)

`--product` is **always** the bare storage key `kylinocr` (Engine terminology table — never
`kylinocr-sdk`/`kylinocr-app`, which would strand consumers pulling the contracted key). Every other
dimension — the **edition** and the SDK **language** segment — rides inside the composite
`--platform` slot. `EDITION_SLOT` maps a staged product slug onto its edition prefix and **fails
closed** on an unmapped slug, so adding an edition is a one-line table change rather than a silent
split of the version across two store releases.

#### Release completeness gate (U-4)

`publish` validates the MERGED builder set against `EXPECTED_RELEASE_SLOTS` (scripts/build.py) **before
any `kyart publish` call**, so a partial hub gather (e.g. one that copied only the macOS builder's
`build/dist`) cannot upload an incomplete SDK while the run stays green. The contract set for KylinOCR is
the desktop native `cpp` cores (`darwin-x64`, `darwin-arm64`, `windows-x64`, `windows-arm64`, `linux-x64`,
`linux-arm64`), the device-native cores (`ios-arm64`, `android-arm64`, `ohos-arm64`), and the six
platform-independent language bindings, each produced **exactly once** (`dart-any`, `python-any`,
`rust-any`, `go-any`, `ts-any`, `wasm-any`). Three slots are blocked today (`windows-arm64`,
`linux-arm64`, `wasm-any`) and are subtracted from the requirement — see "Blocked deliverables" above.

A missing slot is **always fatal**; an unexpected/extra slot (typically a duplicate `*-any` producer or a
mis-tagged asset) is fatal under `--strict` and a loud warning otherwise. This is the backstop for the
Woodpecker rule that **every `*-any` binding has a single builder** (the macOS agent) — the Windows agent
ships `cpp` cores only, so the two hosts never collide in `build/dist/`.


### Lightweight switches (keep the single entry cheap enough to run daily)

The entry point stays single — heavy steps are switched off by flags, never bypassed
by hand-running the toolchain:

| Switch | Effect | Controls |
|--------|--------|----------|
| `--dry-run` | print every command, execute nothing (zero side effects: no install/write/delete/network) | `run()` / `rmtree()` / `copy2()` / `ensure_layout()` / packaging staging |

The per-language steps here have no separately addressable install/SDK/package phase
in this script, so only the universally applicable switch is generated (skill plan B5:
switches per B3 resolution; per-language switches can be added as those phases land).

### `--strict` two-tier semantics (ScriptContract §3.4)

| Mode | When toolchain missing | Usage |
|------|------------------------|-------|
| default (local) | prints `skip [lang]`, continues with other languages | runs on any machine |
| `--strict` (CI) | **fatal error**, fails immediately | ensures CI is not "green but missing pieces" |

### `clean` gradient (OutputFolder §6.2)

| Form | Action | Clears `build/.cache` |
|------|--------|:---:|
| `clean` (default) | `rm -rf build/<p>/<c>` | **No** |
| `clean:artifact` | clears `bin` / `lib` / `pkg` / `stage` **and `build/dist/`** (the delivery staging root, so a previous version's assets cannot be published by mistake) | **No** |
| `clean:obj` | clears `obj` / `gen` | **No** |
| `clean:cache` | `rm -rf build/.cache` | Yes (only this tier, and explicit) |
| `clean:all` | `rm -rf build` | Yes (full restart) |

> Red line: the default `clean` **must not** delete `build/.cache`, otherwise every clean triggers a full re-download of dependencies.

> `clean` resolves its target through the same platform validator as `build` / `package`, with
> `--allow-cross` forced on. It therefore also honours the repo's producible set: on a macOS host
> `clean --platform darwin-arm64` is fine, while a capability-only slug this repo does not build
> (e.g. `linux-arm64`) fails at argument time rather than acting on a directory that can never exist.
> `clean:cache` and `clean:all` return before that resolution, so they need (and accept) no
> `--platform`.

## Output layout (OutputFolder §0 / §2)

```
build/
├─ .cache/                             # dependency + KylinArtifacts tooling cache: the ONLY directory CI caches (§6.3)
├─ host/<config>/                      # build-machine tools, created only for a CROSS target
│   └─ {obj,bin}                       #   (native + `any` builds do not create it)
├─ <platform>/<config>/                # per-target working tree
│   └─ {gen,obj,lib,bin,stage,test,pkg}
└─ dist/                               # delivery staging root: output of package, input of publish
```

`build/` is the SINGLE artifact root: there is no second top-level `out/`, `dist/`, `target/` or
`bin/`. `build/dist/` is not one — it lives *inside* `build/` and is the mandatory delivery
staging location (OutputFolder §0 / Engine §2).

## host → target matrix (Engine §3 · capability authority)

| Build host | Capability envelope |
|---|---|
| macOS | `darwin-arm64` `darwin-x64` `ios-arm64` `ios-sim-*` `android-arm64` `linux-x64` `linux-arm64` `ohos-arm64` `wasm32` |
| Windows | `windows-x64` `windows-arm64` `android-arm64` `linux-x64` `linux-arm64` `ohos-arm64` `wasm32` |
| Linux | `linux-x64` `linux-arm64` `android-arm64` `ohos-arm64` `wasm32` |

The table above is the capability envelope, not a promise that this repository has implemented
all of those toolchains. `scripts/build.py` intersects it with KylinOCR's current producible set:
macOS → `darwin-x64` / `darwin-arm64` (+ the `dart-any` / `python-any` bindings), Windows → `windows-x64` (and, via WSL2 running as a Linux host, the `linux-x64` core), Linux → `linux-x64` as its native core.
`any` remains host-independent for the Dart and Python packages. iOS / Android / OHOS native cores are
built per consumer, and no Linux/Windows cross toolchain is wired into `run_step()` yet;
requesting one of those targets therefore fails immediately instead of producing a mislabeled asset.

`wasm32` / `ios-sim-*` are **build-time** slugs only, and **never enter asset names** (Engine §3 "build-time vs publish-time").

`any` (platform-independent assets, ScriptContract §4 / PackageConfig §2) is **host-independent**: every host
builds it and it never needs `--allow-cross`, so it is deliberately absent from the three rows above
(which list only `<os>-<arch>` targets).

## CI wiring (Engine §4.1 / §6.1)

The workflow YAML only does thin orchestration: triggers, matrix→script-parameter mapping, secrets, publish glue.
Every build/test step is a single line `build <cmd>` and **must carry `--strict`**; no `run:` line in the
YAML may contain a toolchain command (`g++` / `npm run` / `cargo build` / `gradle` / `swift build` /
`cmake` / `flutter …`) — those live only here. Toolchain names may appear in the YAML as *prose* inside
an evidence comment (the per-host capability notes), which is why the check is "no inlined command in
any `run:`/`commands:` entry", not "zero occurrences anywhere in the file".

## KylinOCR implementation notes (this repo)

`run_step()` is **implemented** — `build.py` is the finished, contract-conformant script (it is not a
bare scaffold). The KylinOCR-specific behaviour:

- **`cpp` (native core).** Built via CMake from `core/local/CMakeLists.txt` (the generator is Ninja when
  the host has it, else CMake's platform default — forcing Ninja made the core unbuildable on a host
  without it, which `--strict` turns into a hard failure). Requires two external deps that are **not** in
  this repo — **ONNX Runtime** (via `ONNXRUNTIME_INCLUDE_DIR` / `ONNXRUNTIME_LIBDIR`) and the
  **KylinMask SDK** (the app-owned `vendor/kylinmask` link materialized by
  `scripts/pull-kylinmask.py`, or an explicit `--kylinmask-dir` build argument). When it is absent the step
  **skips locally and fails under
  `--strict`** (`_missing_core_dep()`): the core is a declared deliverable, so CI must not go green
  without it while a developer keeps the convenience skip. On a provisioned machine it produces
  `kylinocr-<version>-<platform>.tar.gz` (the platform-addressed `lib/<os>-<arch>/` tree plus
  `include/` and the package root documents)
  into `pkg/`. The macOS arch is pinned from the **requested** target slug
  (`darwin-arm64` → `arm64`, `darwin-x64` → `x86_64`) so a mislabeled artifact cannot be produced.
  iOS / Android / OHOS native cores are **not** built centrally (per-consumer SPM / Gradle / ohpm) — the
  `cpp` step skips those slugs so it never publishes a mislabeled host library.
- **Store pin for the consumption stage.** `scripts/store_pin.py --manifest
  <checkout>/manifest.json --product kylinocr --version <tag> --platform <slug>` prints
  `<sha256>  <filename>` for exactly one published asset, or exits 1 naming what it searched
  (unknown product / version / platform, ambiguous rows, invalid digest). The `consume-test-package`
  job feeds that pin to `build.py test` through `KYLIN_PUBLISHED_SHA256`, so the digest compared
  against the archive is the one the STORE recorded — computing it from the pulled file would make
  the check a tautology.
- **`dart`.** Assembles a self-contained `kylin_ocr` package
  (`build/<p>/<c>/pkg/kylinocr-<version>-dart-any.tar.gz`) from `wrappers/dart/`, validated with
  `flutter pub get` + `dart pub publish --dry-run`. No models: the `-data-any` package owns them.
- **`python`.** Assembles the self-contained `kylin_ocr` ctypes package
  (`build/<p>/<c>/pkg/kylinocr-<version>-python-any.tar.gz`) from `wrappers/python/`, validated with
  `py_compile` + a module import against the STAGED copy. No models (same single-owner rule).
  It is a **pure-Python** binding — no compiled
  extension — so the native libs are not bundled; consumers unpack the per-platform
  core asset next to the package or under `<version>/lib/<os>-<arch>/` (the same
  source-only contract as `dart-any`, see the adopted contract above). `test`
  always runs the structural compile + import, and additionally runs an ABI smoke when
  the app-owned stage holds a `libkylin_ocr.*` (libs present but unloadable fail the step).
- **`swift`.** Assembles the thin SwiftPM **source** package
  (`build/<p>/<c>/pkg/kylinocr-<version>-swift-any.tar.gz`) from `wrappers/swift/`, validated on the
  STAGED copy with `swift package dump-package` (manifest
  parse, no Apple SDK needed; the macOS CI row's Swift sample remains the real compile gate). This is
  the source-consumed shape of `rust-any` / `go-any` / `ts-any`, and it is why `swift` belongs to
  `SOURCE_ONLY_BUILD_LANGS`: a builder without a Swift toolchain still ships the package.
- **`java`.** Compiles `wrappers/java/` into the thin `kylinocr-<version>-java-any.jar` with
  `javac --release 22` + `jar` (no Maven: the `pom.xml` stays the consumer's metadata, and the macOS
  lane provisions the JDK 22 that the canvas targets but no `mvn`). The wrapper uses the FINAL Panama
  API (`java.lang.foreign`, JEP 454), so a JDK 21 `javac` is a real blocker, not a warning:
  `java_release_problem()` reports it, the best-effort tier SKIPS, and `--strict` fails — a source
  tarball is never staged as a stand-in. `java` is deliberately NOT in `SOURCE_ONLY_BUILD_LANGS`.
  Neither wrapper's manifest joins `EXTRA_VERSION_MANIFESTS` — a wrapper ships its own independent
  version and the release gate compares only the root `VERSION` / `kylin_ocr.version`.

**Retired entries (single-entry policy).** `scripts/package.sh` (a second native-core
build entry) and `scripts/publish-kylinocr.py` (a second publish endpoint that wrote the
legacy store products `kylinocr-libs` / `kylinocr-models` / `kylinocr-dart`) are **removed**.
Everything they did is now a subcommand of this script: the native-core build/install is
`build --lang cpp`, and every store publish is `publish` — which addresses the modern shape
(one product, `kylinocr`, with the composite `dart-any` / `python-any` / `<os>-<arch>` slots). Do not
reintroduce a second entry point; extend this script instead.

**Version source of truth.** The repo-root [`VERSION`](../VERSION) file (`0.1.0` → `v0.1.0`), with
[`kylin_ocr.version`](../kylin_ocr.version) (`v0.1.0`) as the consumer-facing mirror in the plain-version
tier. The wrapper manifests (`wrappers/dart/pubspec.yaml` is `1.0.0`, `wrappers/python/pyproject.toml`
is `0.1.0`, `wrappers/java/pom.xml`) carry their **own** independent versions and are intentionally
**excluded** from the probe set (they are not at the repo root and are not listed in
`EXTRA_VERSION_MANIFESTS`), so the `--strict` `tag == manifest` gate only compares against those two
files (ScriptContract §3.3).
`kylinartifacts.json` is probed FIRST (it is a manifest-shaped file) but declares no `version` key — it
pins dependency versions, not the product's — so it contributes no hit to the gate.

**Runtime dependency (`kylinartifacts.json` + `vendor/`).** The C++ core links the **KylinMask** binary
package. The *declaration* is the committed [`kylinartifacts.json`](../kylinartifacts.json) (direct
dependencies only) and the *pins* are the committed
[`kylinartifacts.lock`](../kylinartifacts.lock) (the whole closure, each entry marked direct/transitive).
Materialize it with the thin wrapper — the only place the product name is hard-coded:

```bash
python3 scripts/pull-kylinmask.py            # dev: pull + link + write the lock
python3 scripts/pull-kylinmask.py --frozen    # single-platform CI: strict, lock-pinned
```

`kyart install` resolves the CLI itself (`--kylinartifacts-dir` > `KYLINARTIFACTS_DIR` >
`$KYLIN_OPC_DIR/KylinArtifacts` > a one-off clone into `build/.cache/kylinartifacts`), sha256-verifies
the package and links it at the gitignored `vendor/kylinmask/`; `build.py` resolves that
app-owned link directly. Multi-slice CI rows may pass `--kylinmask-dir <root>` explicitly.
Do **not** clone the KylinArtifacts git repo or hand-copy a binary.

**Non-interactive restore (TODO-027).** `build`, `test` and `deps` prove the committed
manifest/lock/store-slot/vendor-link contract from local bytes before starting KyArt or
Git. A proven tree prints `==> deps already satisfy kylinocr kylinartifacts.lock; skip kyart install` and makes no subprocess; an unproven tree restores only through a
process-scoped empty Git credential helper. `--force-install` restores even when ready,
`--skip-install` is a hard override, and the conflicting pair fails closed. The
private-mirror opt-out is `KYLIN_ALLOW_GUI_CRED=1`; it removes only static empty
helpers and keeps real `GIT_CONFIG_*` pairs (including token rewrites). Child output
is captured, redacted and replayed; failures write a sanitized artifact under the
system temp directory (`$TMPDIR/kylinocr/bootstrap-logs/`). CI runs the same
[`scripts/with_git_env.py`](with_git_env.py) wrapper for every KyArt/tooling-Git step.
See the [non-interactive dependency bootstrap best practice](../../../../KylinLab.OPC/KylinLab.OPC.Engineering/best_practice/non-interactive-dependency-bootstrap-keychain-popups.md)
for the shared contract; the link is contract-level and need not resolve on CI.

**The store is private, so the pull needs credentials — and that is a CI contract, not an
afterthought.** The tooling reads `GITHUB_TOKEN` (GitHub-mirror release assets, via `gh`) and
`GITEE_TOKEN` (the Gitee primary's `manifest.json`), while the fleet's *secrets* are named
`GH_CI_PUBLIC_TOKEN` / `GITEE_RELEASE_TOKEN`. Every workflow step that touches the store maps
those secrets into the names the tooling reads, using the host's native mechanism:
GitHub Actions declares them in step-level `env:` (for example `GITHUB_TOKEN: ${{ secrets.GH_CI_PUBLIC_TOKEN }}`
and `GITEE_TOKEN: ${{ secrets.GITEE_RELEASE_TOKEN }}`), while Woodpecker declares step-level
`settings` via `from_secret` and maps them inside that step's commands with
`export GITHUB_TOKEN="$GH_CI_PUBLIC_TOKEN"` / `export GITEE_TOKEN="$GITEE_RELEASE_TOKEN"`.
Never rely on an ambient agent-env variable for this: a step runs with a **repointed `HOME`**, so `gh`
has no stored login and an unmapped credential silently degrades to an anonymous request that the
private mirror answers with `release not found`. (Verified on the fleet: unmapped ⇒ `gh release
download … failed / release not found`; mapped ⇒ `sha256 ok` + link.)

**A missing package is loud, not fatal-by-accident.** The core *links* KylinMask at CMake time
(`core/local/CMakeLists.txt` `FATAL_ERROR`), so the cpp step's two-tier behaviour is: **`skip [lang]`
locally** and **hard failure under `--strict`** (`_missing_core_dep()`) — CI must never report green
with a declared deliverable (the native core) absent, and the platform-independent `dart` / `python`
packages are not substitutes for it. Upstream of that, the macOS builders run
`scripts/pull-kylinmask.py` as a
REQUIRED step (unlike KylinLogger, whose sink merely fails closed).

**Distribution (Engine §11 / B.4b — SDK binary path).** Every asset is published to **KylinArtifacts**
(`product: kylinocr`, the bare storage key) by `publish` — per-platform native **core slices** plus the
thin `-any` language wrappers. That is the WHOLE story on the Woodpecker fleet. The declared external
channel is `github-release` only (`kylin_app/apps/KylinOCR/config.yaml` — `channels: [github-release]`,
**no** `gitee-release`: SDK rule B.3b forbids binary mirroring), which routes to the external release
repo **`KylinLabAI/KylinOCR-SDK`** — created on demand by `.github/workflows/release.yml` on the GitHub
mirror, and consumed via `kyart install` (consume-kylin-sdk) from KylinArtifacts; the GitHub Release mirror is a fallback asset source. The repo does not
exist until that workflow's first release creates it, so a `404` on it is expected, not a fault.

> **Recorded inconsistency (pre-existing, not introduced here).** `config.yaml` declares no
> `gitee-release` channel, yet `.github/workflows/release.yml` still carries a live `mirror-gitee` job
> for `KylinOCR-SDK`. The two disagree; the workflow was left untouched because it is the
> GitHub-mirror track and changing its distribution target is a separate decision. Flagged so the next
> release does not silently mirror to a channel the config forbids.

## CI wiring (this repo)

- **GitHub Actions** — `.github/workflows/{ci,release,nightly,cleanup}.yml`, the track that serves the
  declared `github-release` channel (the external `KylinLabAI/KylinOCR-SDK` release repo). The release
  cadence is `sdk-e2e-sample-app-matrix` §8.3:
  - **pull request** — `ci.yml` `pr-offline`: union build/package + quality gate, offline (no store, no
    publish). **Recorded deviation from §8.3's PR row** (which also builds the native core): this stage
    cannot provision ONNX Runtime / KylinMask without the store, so it builds every `-any` binding and
    runs the build script's full self-test suite; `--platform any` has no binaries to execute, so the
    per-language runtime tiers are skipped by design and the native runtime matrix is the `-rcN` stage.
  - **`-rcN` pre-release** (manual dispatch) — `ci.yml`: full native matrix + E2E gate, then
    `publish --strict` to KylinArtifacts, then `consume-test-package`, which pulls the just-published
    `linux-x64` core back out of the store with `kyart pull`, pins the sha256 the STORE recorded
    (`scripts/store_pin.py` — never a digest computed from the pulled file, which would make the
    check a tautology), and re-runs the E2E gate against that archive. That covers the
    store-CONSUMPTION path a QA user takes; a missing slot, an unknown manifest row, a pin/pull
    disagreement or a digest mismatch is red. **Recorded deviation from §8.3's ordering** (publish
    the candidate, then E2E the published `<rcN>` bytes) remains for the native rows: each row
    proves the LOCALLY BUILT candidate, and `publish` uploads exactly those `build/dist/` bytes
    without recompiling (Engine §4.1/§4.3) — the consumption job then proves the same bytes after
    upload. One gap stays recorded rather than claimed: no cell runs the wrapper runtime tiers
    (`flutter analyze`/`flutter test`, `py_compile`+import), because `--platform any` has no
    binaries and every native row selects `--lang cpp`.
  - **nightly** — `nightly.yml` (`schedule`): the same desktop-native E2E matrix under `--strict`; the
    real-device cells stay blocked in the plan (no device provisioning in this fleet).
  - **official `v*`** (manual dispatch) — `release.yml`: official track, then the separate
    `official-smoke` job re-downloads the asset **from the user-facing release repo**
    (`gh release download`) and runs it digest-pinned against the release's own `.sha256` sidecar
    (C15). It proves the release-channel resolution and digest, not the KylinArtifacts store path;
    `mirror-gitee` and `notify` depend on it, so a red smoke blocks the mirror and the "Released"
    notice.
  `cleanup.yml` is scheduled. Tag auto-trigger stays disabled (`app-ci-workflow-creator`).
  Two tag sets, never one rule for both: the **source tag** (this repo, the value
  `--version` carries) is the bare version `v0.1.0` / `v0.1.0-rc1` — Engine §12–§14 and the
  quick-reference "Source tag" row; the **KylinArtifacts release tag** (shared central repo,
  global across products) is `<product>-v<version>`, e.g. `kylinocr-v0.1.0`, with bare
  versions forbidden there, and `kyart publish` creates it from the bare source tag. These
  run on the **GitHub mirror** (`github.com/KylinLabAI/KylinOCR`, this repo's
  `source_repo_mirror`), which a Gitee tag push syncs — the source repo's own remote is
  Gitee-only.
  **Recorded deviation from the CI generator contract:** `app-ci-workflow-creator` describes the GitHub
  backend as `workflow_dispatch`-only, and the tag-push trigger stays disabled here; the `pull_request`
  and `schedule` triggers are ADDED because §8.3 requires those two cadence stages, and both are
  definition-only (they never publish).
  **Note:** every call site passes `--config` AFTER the subcommand (`build.py build --config release`),
  because `--config` is a subcommand option and argparse cannot match a subparser option that precedes
  the subcommand name.
- **Woodpecker** (KylinLab self-hosted fleet, no forge webhook) — ONE WORKFLOW PER FILE, one file
  per OS, because a `.woodpecker/<name>.yaml` file IS one workflow and `labels:` is a
  workflow-level key. The Windows builder exists and is wired in:
  - pre-release (`vX.Y.Z-rcN`): `ci-macos.yaml` (`darwin/amd64` — darwin-x64 + darwin-arm64 cores
    + the `dart-any` / `python-any` bindings) and `ci-windows.yaml` (`windows/amd64` — windows-x64
    core + the linux-x64 core via WSL2, **cpp ONLY**) both run, then `ci-hub.yaml` (`linux/amd64`)
    `depends_on: [ ci-macos, ci-windows ]` gathers BOTH bridges and publishes.
  - official (`vX.Y.Z`): `release-verify.yaml` (`linux/amd64`, the tag ↔ `VERSION` gate) →
    `release-macos.yaml` (`darwin/amd64` — darwin cores + `dart-any` / `python-any`) and
    `release-windows.yaml` (`windows/amd64` — windows-x64 + linux-x64 via WSL2, cpp ONLY) →
    `release-hub.yaml` (`linux/amd64`) `depends_on: [ release-macos, release-windows ]`.
  The platform-independent `dart-any` / `python-any` bindings are produced ONCE on macOS, never on
  Windows, so the two hosts never collide in `build/dist/`. Cross-agent artifacts hand off over the
  zero-credential LAN Samba bridge under the repo-scoped run key
  `<owner>-<repo>/<pipeline-number>/macos/dist` and `.../windows/dist`, each with a
  `_meta/<os>.txt` provenance stamp the hub verifies before it copies. Every file is
  MANUAL-TRIGGER SAFE: `when.event: [tag, manual]` (the server's only trigger path hard-codes
  `event: manual`) plus a `when.evaluate` track gate, with an in-script `-rc`/official guard as
  the second layer.
  **Cadence coverage:** Woodpecker carries the `-rc` and official stages only. It has no forge
  webhook, so it cannot observe a pull request (stage 1), and the fleet attaches no physical
  devices, so the nightly trend job has no runner there (stage 3); both are GitHub-only by
  design, which is why the stage-1/3 definitions live in `ci.yml` / `nightly.yml` alone.

Both backends call **only** `scripts/build.py` — no inlined build commands.
