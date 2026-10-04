# kylinocr in-repo build script

The **single build entry point** shared by local + CI. The command an engineer runs locally is exactly what the CI runner runs
(ScriptContract §0 / §2; Engine §4.1).

Recommended path: `scripts/build.py`.

## Subcommands (ScriptContract §2; missing any one is non-compliant)

| Call | Purpose | Network |
|------|---------|:---:|
| `python3 scripts/build.py build --platform <p> --version <v> [--lang …] [--allow-cross] [--strict]` | build; artifacts land in `build/<p>/<c>/` | No |
| `python3 scripts/build.py test [--platform <p>] [--lang …] [--allow-cross] [--strict]` | per-language smoke + cross-language conformance | No |
| `python3 scripts/build.py clean[:artifact\|:obj\|:cache\|:all]` | graded cleanup | No |
| `python3 scripts/build.py package --platform <p> --version <v> [--allow-cross]` | collect + rename by asset name, land in `build/dist/` | No |
| `python3 scripts/build.py publish …` | build + publish to KylinArtifacts (the only step that necessarily touches the network) | Yes |

## Parameters (ScriptContract §3)

| Parameter | Rule | Anchor |
|-----------|------|--------|
| `--lang` | language subset; full value set: ScriptContract §3.1; the value → asset-token mapping in this section is the sole authority (copy: `app-release-build-script-creator/references/lang-token-map.md`) | §3.1 |
| `--platform` | `any` or `<os>-<arch>`; **must be explicitly pinned**; anything outside the set errors directly, no silent downgrade. The whole validator (slug set → host capability matrix → this repo's producible set) runs on `build` / `test` / `package` / `clean`, and on the `publish` fallback path; only the already-populated-`build/dist/` publish path skips it, because there every asset is addressed by its own filename | §3.2 |
| `--version` | CI passes an exact v-prefixed version, strictly consistent with the source tag; when omitted, read the repo package manifest (a `dev` fallback is an anti-pattern) | §3.3 |
| `--strict` | **required for CI**: missing toolchain = fatal; also makes the tag == manifest gate fatal; local best-effort (prints `skip [lang]`) | §3.4 |
| `--allow-cross` | opens a non-host-native target inside the Engine §3 capability matrix, **and** only where this repo has actually implemented that target (`PRODUCIBLE_MATRIX`) — a matrix target with no matching toolchain in `run_step()` fails at argument time instead of producing a mislabeled asset. It applies wherever `--platform` is resolved: `build`, `test`, `package` and `clean` (all four call the same validator; `clean` passes `allow_cross=True` unconditionally). **Never required for `--platform any`** (host-independent, nothing to cross-compile). On `publish` it is accepted but unnecessary **when `build/dist/` is already populated**: that path addresses each staged asset by its own filename and never re-validates the platform against the host matrix. On the fallback path (`build/dist/` empty → `publish` calls `build` + `package`) the validator does run, so the flag behaves exactly as it does for those subcommands | §3.2 |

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
(`kylinasr` → `kylinasr.version` / `kylin_asr.version`). The last resort is the repo's own latest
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
> staged, run `clean:artifact` / `clean:all` or remove `build/dist/` yourself — otherwise
> `publish` forwards the stale file (it only fails on a version mismatch, not on staleness). CI
> is unaffected: each local-backend workflow runs in a fresh workspace.

> **Recorded decision — the `-any` language assets are source-only by design.** The SDK rule for a
> language package is "one `<language>-any` per version that embeds every published platform's core lib
> under `lib/<os>-<arch>/`, and a package step that finds ZERO native tarballs must fail". KylinOCR's
> binding contract is deliberately different and is implemented by the wrapper's own loader
> (`wrappers/dart/lib/src/ffi/kylin_ocr_bindings.dart` resolves `<package-root>/lib/<os>/<arch>/`,
> i.e. `lib/macos/x86_64`, not `lib/<os>-<arch>`; `wrappers/python/kylin_ocr/__init__.py` reads
> `KYLIN_OCR_LIB_DIR`): the bindings ship the wrapper **source** + the ONNX models and the native core
> travels as its own per-platform asset (`<product>-<version>-<os>-<arch>.tar.gz`), which consumers
> place under `lib/<os>/<arch>/` — the documented `scripts/fetch_kylin_ocr.py` flow implements exactly
> that for the **Dart** loader — or, for **Python**, unpack the core asset and point
> `KYLIN_OCR_LIB_DIR` at it. Embedding the cores here would require changing the bindings' runtime
> lookup layout — an
> application-semantics change, not a build/orchestration one — so it is **not** done silently. This is
> the same class of gap as an inexpressible store slot: a recorded, loud decision. Revisit together with
> the loaders if the unified `lib/<os>-<arch>` layout is ever adopted.

#### `publish` environment (ScriptContract §2.5)

`publish` is the ONLY network step and the ONLY publish endpoint; it attaches `--release-type`
itself (`-rcN` ⇒ `non-official`) so callers never pass it (Engine §4.4). It publishes every
`build/dist/<product>-<version>-*` asset with **no `--platform` argument** — the store slot is
derived from the asset's own name, and a language binding is addressed by its **composite** slot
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

#### Release completeness gate (U-4)

`publish` validates the MERGED builder set against `EXPECTED_RELEASE_SLOTS` (scripts/build.py) **before
any `kyart publish` call**, so a partial hub gather (e.g. one that copied only the macOS builder's
`build/dist`) cannot upload an incomplete SDK while the run stays green. The contract set for KylinOCR is
the four native `cpp` cores (`darwin-x64`, `darwin-arm64`, `windows-x64`, `linux-x64`) plus the two
platform-independent language bindings, each produced **exactly once** (`dart-any`, `python-any`).

A missing slot is **always fatal**; an unexpected/extra slot (typically a duplicate `*-any` producer or a
mis-tagged asset) is fatal under `--strict` and a loud warning otherwise. This is the backstop for the
Woodpecker rule that **every `*-any` binding has a single builder** (the macOS agent) — the Windows agent
ships `cpp` cores only, so the two hosts never collide in `build/dist/`.

### `--strict` two-tier semantics (ScriptContract §3.4)

| Mode | When toolchain missing | Usage |
|------|------------------------|-------|
| default (local) | prints `skip [lang]`, continues with other languages | runs on any machine |
| `--strict` (CI) | **fatal error**, fails immediately | ensures CI is not "green but missing pieces" |

### `clean` gradient (OutputFolder §6.2)

| Form | Action | Clears `build/.cache` |
|------|--------|:---:|
| `clean` (default) | `rm -rf build/<p>/<c>` | **No** |
| `clean:artifact` | clears only `bin` / `lib` / `pkg` / `stage` | **No** |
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
├─ <platform>/<config>/                # per-target working tree
│   └─ {gen,obj,lib,bin,stage,test,pkg}
└─ dist/                               # delivery staging root: output of package, input of publish
```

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
  **KylinMask SDK** (via `KYLINMASK_DIR`, the consume-kylin-sdk contract name, or its repo/CMake alias
  `KYLINMASK_ROOT`, else the vendored `vendor/kylinmask` link materialized by
  `scripts/pull-kylinmask.py`). When either is absent the step **skips locally and fails under
  `--strict`** (`_missing_core_dep()`): the core is a declared deliverable, so CI must not go green
  without it while a developer keeps the convenience skip. On a provisioned machine it produces
  `kylinocr-<version>-<platform>.tar.gz` (lib + include)
  into `pkg/`. The macOS arch is pinned from the **requested** target slug
  (`darwin-arm64` → `arm64`, `darwin-x64` → `x86_64`) so a mislabeled artifact cannot be produced.
  iOS / Android / OHOS native cores are **not** built centrally (per-consumer SPM / Gradle / ohpm) — the
  `cpp` step skips those slugs so it never publishes a mislabeled host library.
- **`dart`.** Assembles a self-contained `kylin_ocr` package
  (`build/<p>/<c>/pkg/kylinocr-<version>-dart-any.tar.gz`) from `wrappers/dart/` + the ONNX models under
  `core/local/models/`, validated with `flutter pub get` + `dart pub publish --dry-run`.
- **`python`.** Assembles the self-contained `kylin_ocr` ctypes package
  (`build/<p>/<c>/pkg/kylinocr-<version>-python-any.tar.gz`) from `wrappers/python/` + the ONNX models
  under `core/local/models/`, validated with `py_compile` + a module import against the STAGED copy.
  It is a **pure-Python** binding — no compiled
  extension — so the native libs are not bundled; consumers unpack the tarball and point
  `KYLIN_OCR_LIB_DIR` at a per-platform
  core asset (the same source-only contract as `dart-any`, see the recorded decision above). `test`
  always runs the structural compile + import, and additionally runs an ABI smoke when
  `KYLIN_OCR_LIB_DIR` holds a `libkylin_ocr.*` (an existing-but-empty directory stays on the
  structural tier; libs present but unloadable fail the step).
- **`swift` / `java` — NOT declared.** `wrappers/swift` (SwiftPM + `dlopen` FFI) and
  `wrappers/java` (JVM Panama FFI, no JNI bridge to compile) are real, source-consumed bindings, but
  they are deliberately **absent from `LANGS`**: neither stages a
  `<product>-<version>-<language>-any` asset, so nothing would ever reach KylinArtifacts, and `java`
  needs a Maven toolchain (plus the JDK the `pom.xml` targets) that exists on no host of the CI fleet.
  Rule 15 requires the CI `--lang` union to cover **every** declared binding, so declaring them would
  mean CI either dies under `--strict` or silently skips them — the drift that rule forbids. **Open
  item:** give each a `run_step()` packaging step (a `swift-any` / `java-any` asset) and a toolchain on
  a builder host, then declare it here. Its manifest still does **not** join `EXTRA_VERSION_MANIFESTS`
  — a wrapper ships its own independent version and the release gate compares only the root
  `VERSION` / `kylin_ocr.version`. Until then consumers take them from source
  (`wrappers/README.md`).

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
the package and links it at the gitignored `vendor/kylinmask/`; `build.py` then finds it through
**`KYLINMASK_DIR`** (the consume-kylin-sdk contract name) or **`KYLINMASK_ROOT`** (this repo's CMake
spelling / `core/local/README.md`) — either wins over the vendor link. Do **not** clone the
KylinArtifacts git repo or hand-copy a binary.

**The store is private, so the pull needs credentials — and that is a CI contract, not an
afterthought.** The tooling reads `GITHUB_TOKEN` (GitHub-mirror release assets, via `gh`) and
`GITEE_TOKEN` (the Gitee primary's `manifest.json`), while the fleet's *secrets* are named
`GH_CI_PUBLIC_TOKEN` / `GITEE_RELEASE_TOKEN`. Every workflow step that touches the store —
**builder and hub alike** — declares those two secrets via `from_secret` and maps them in the step's
own command (`export GITHUB_TOKEN="$GH_CI_PUBLIC_TOKEN"`, `export GITEE_TOKEN="$GITEE_RELEASE_TOKEN"`).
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
(`product: kylinocr`) by `publish`; the official release is also mirrored to the external **`KylinOCR-SDK`**
Gitee repo. Per-platform native tarballs + the consolidated `-any` language packages.

## CI wiring (this repo)

- **GitHub Actions** — `.github/workflows/{ci,release,cleanup}.yml` (legacy mirror). `ci.yml`
  reacts to `v*-rc*` (internal QA → KylinArtifacts); `release.yml` reacts to `v*` excluding
  `!v*-rc*` (official → KylinArtifacts + the `KylinOCR-SDK` mirror); `cleanup.yml` is scheduled.
  The authoritative CI for this repo is the Woodpecker fleet below.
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

Both backends call **only** `scripts/build.py` — no inlined build commands.
