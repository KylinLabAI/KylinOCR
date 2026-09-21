# kylinocr in-repo build script

The **single build entry point** shared by local + CI. The command an engineer runs locally is exactly what the CI runner runs
(ScriptContract §0 / §2; Engine §4.1).

Recommended path: `scripts/build.py`.

## Subcommands (ScriptContract §2; missing any one is non-compliant)

| Call | Purpose | Network |
|------|---------|:---:|
| `python3 scripts/build.py build --platform <p> --version <v> [--lang …] [--strict]` | build; artifacts land in `build/<p>/<c>/` | No |
| `python3 scripts/build.py test [--lang …] [--strict]` | per-language smoke + cross-language conformance | No |
| `python3 scripts/build.py clean[:artifact\|:obj\|:cache\|:all]` | graded cleanup | No |
| `python3 scripts/build.py package --platform <p> --version <v> [--allow-cross]` | collect + rename by asset name, land in `build/dist/` | No |
| `python3 scripts/build.py publish …` | build + publish to KylinArtifacts (the only step that necessarily touches the network) | Yes |

## Parameters (ScriptContract §3)

| Parameter | Rule | Anchor |
|-----------|------|--------|
| `--lang` | language subset; full value set: ScriptContract §3.1; the value → asset-token mapping in this section is the sole authority (copy: `app-release-build-script-creator/references/lang-token-map.md`) | §3.1 |
| `--platform` | `any` or `<os>-<arch>`; **must be explicitly pinned**; anything outside the set errors directly, no silent downgrade | §3.2 |
| `--version` | CI passes an exact v-prefixed version, strictly consistent with the source tag; when omitted, read the repo package manifest (a `dev` fallback is an anti-pattern) | §3.3 |
| `--strict` | **required for CI**: missing toolchain = fatal; also makes the tag == manifest gate fatal; local best-effort (prints `skip [lang]`) | §3.4 |
| `--allow-cross` | `build`/`package`/`publish` share the same semantics: open non-host-native targets within the Engine §3 matrix. **Never required for `--platform any`** (host-independent, nothing to cross-compile) | §3.2 |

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
the script (one implementation for local + CI); ci.yml must NOT inline a version comparison.

#### `package` sources (`PACKAGE_SOURCES`, OutputFolder §0)

`package` collects **only** the subdirectories listed in `PACKAGE_SOURCES`. The scaffold default is
`("bin", "lib", "pkg")`; **this repo narrows it to `("pkg",)`** because the deliverable is the
`dart-any` package plus per-platform native cores, each already a pre-named tarball in `pkg/` — so the
intermediate `.so` / `.dylib` / `.a` left in `lib`/`bin` are NOT published as assets. A staged file
that already carries the canonical asset name (including a `<language>` segment) is copied **verbatim**;
only un-named files are renamed to the App form.

#### `publish` environment (ScriptContract §2.5)

`publish` is the ONLY network step and the ONLY publish endpoint; it attaches `--release-type`
itself (`-rcN` ⇒ `non-official`) so callers never pass it (Engine §4.4). It publishes every
`build/dist/<product>-<version>-*` asset, deriving `--platform` from the filename. The
KylinArtifacts CLI is resolved from env `KYLINARTIFACTS_DIR`, else `$KYLIN_OPC_DIR/KylinArtifacts`
— it is **not** a package-manager install. Missing CLI or missing assets ⇒ **hard failure**
(an unfilled publish must never report green).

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

## Output layout (OutputFolder §0 / §2)

```
build/
├─ .cache/                             # dependency + KylinArtifacts tooling cache: the ONLY directory CI caches (§6.3)
├─ <platform>/<config>/                # per-target working tree
│   └─ {gen,obj,lib,bin,stage,test,pkg}
└─ dist/                               # delivery staging root: output of package, input of publish
```

## host → target matrix (Engine §3 · sole authority)

| Build host | Buildable / publishable targets |
|---|---|
| macOS | `darwin-arm64` `darwin-x64` `ios-arm64` `ios-sim-*` `android-*` `linux-*` `ohos-arm64` `wasm32` |
| Windows | `windows-x64` `android-*` `ohos-arm64` |
| Linux | `linux-x64` `linux-arm64` `android-*` `ohos-arm64` `wasm32` |

`wasm32` / `ios-sim-*` are **build-time** slugs only, and **never enter asset names** (Engine §3 "build-time vs publish-time").

`any` (platform-independent assets, ScriptContract §4 / PackageConfig §2) is **host-independent**: every host
builds it and it never needs `--allow-cross`, so it is deliberately absent from the three rows above
(which list only `<os>-<arch>` targets).

## CI wiring (Engine §4.1 / §6.1)

The workflow YAML only does thin orchestration: triggers, matrix→script-parameter mapping, secrets, publish glue.
Every build/test step is a single line `build <cmd>` and **must carry `--strict`**; the full YAML text
should yield **0 hits** when searching for `g++` / `npm run` / `cargo build` / `gradle` / `swift build`.

## KylinOCR implementation notes (this repo)

`run_step()` is **implemented** — `build.py` is the finished, contract-conformant script (it is not a
bare scaffold). The KylinOCR-specific behaviour:

- **`cpp` (native core).** Built via CMake + **Ninja** from `core/local/CMakeLists.txt`. Requires two
  external deps that are **not** in this repo — **ONNX Runtime** (via `ONNXRUNTIME_INCLUDE_DIR` /
  `ONNXRUNTIME_LIBDIR`) and the **KylinMask SDK** (via `KYLINMASK_ROOT`, or a sibling
  `../KylinMask/KylinMask/dist/packages` checkout). The step is **best-effort**: when either is absent
  it logs a skip and the Dart package is still assembled (source-only, native libs fetched separately by
  consumers). On a provisioned machine it produces `kylinocr-<version>-<platform>.tar.gz` (lib + include)
  into `pkg/`. iOS / Android / OHOS native cores are **not** built centrally (per-consumer SPM / Gradle /
  ohpm) — the `cpp` step skips those slugs so it never publishes a mislabeled host library.
- **`dart`.** Assembles a self-contained `kylin_ocr` package
  (`build/<p>/<c>/pkg/kylinocr-<version>-dart-any.tar.gz`) from `wrappers/dart/` + the ONNX models under
  `core/local/models/`, validated with `flutter pub get` + `dart pub publish --dry-run`.
- **`swift` / `java`.** Built best-effort via `swift build` / `mvn package` when their toolchains are present.

**Version source of truth.** The repo-root [`VERSION`](../VERSION) file (`0.1.0` → `v0.1.0`). The wrapper
manifests (`wrappers/dart/pubspec.yaml` is `1.0.0`, `wrappers/java/pom.xml`) carry their **own**
independent versions and are intentionally **excluded** from the probe set, so the `--strict`
`tag == manifest` gate only compares against `VERSION` (ScriptContract §3.3).

**Distribution (Engine §11 / B.4b — SDK binary path).** Every asset is published to **KylinArtifacts**
(`product: kylinocr`) by `publish`; the official release is also mirrored to the external **`KylinOCR-SDK`**
Gitee repo. Per-platform native tarballs + the consolidated `-any` language packages.

## CI wiring (this repo)

- **GitHub Actions** — `.github/workflows/{ci,release,cleanup}.yml`. `ci.yml` reacts to `v*-rc*` (internal
  QA channel → KylinArtifacts); `release.yml` reacts to `v*` excluding `!v*-rc*` (official → KylinArtifacts
  + `KylinOCR-SDK` Gitee mirror, Docker job omitted — no Dockerfile); `cleanup.yml` is scheduled.
- **Woodpecker** — `.woodpecker/{ci,release}.yaml` on the KylinLab self-hosted fleet
  (`labels: { platform: <os>/<arch> }`; the macOS agent is `darwin/amd64`, **not** `darwin/arm64`).
  Cross-agent artifacts hand off over the LAN Samba bridge.

Both backends call **only** `scripts/build.py` — no inlined build commands.
