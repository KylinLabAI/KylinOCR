# AGENTS.md — KylinOCR

Behavioral guidelines and repo instructions for AI agents working in this SDK repo.

> Behavioral guidelines adapted from Karpathy's CLAUDE.md template.


<!-- ════════════════════════════════════════════════════════════════════════
     PART 1 — STANDARD (generated & maintained by repo-instruction-files skill)
     Do not hand-edit. Regenerate via the skill instead.
     ════════════════════════════════════════════════════════════════════════ -->

## BLOCKING REQUIREMENT — READ THIS FIRST

Before doing any work in any session, your FIRST action MUST be to use the
Read tool to read [README.md](README.md). README.md contains the project
purpose, repository layout, common commands, and development workflow —
all of which OVERRIDE your default assumptions about this repo. Do not
skip this step.


## BLOCKING REQUIREMENT — Read Engineering Docs First

Before implementing ANY feature, you MUST understand the design. Follow these steps in order:

1. **Read [`docs/references.md`](docs/references.md)** — it lists all engineering documents and where to find them.
2. **Read the relevant design doc(s)** from one of these sources (try local first, fall back to repo):
   - **Local** (fastest): follow the junction target listed in `references.md` (`kylin_app/draft/KylinOCR/docs/...`)
   - **Repo** (if local unavailable): fetch from the Gitee URL listed in `references.md`
3. **Do NOT guess or assume** — if a design doc doesn't cover something, flag it. If you can't access a doc, say so.

Which docs to read by task type:

| Task Type | Docs to Read |
|-----------|--------------|
| New feature | `engineering/requirement.md` → `engineering/solution.md` → `engineering/core_module_design.md` |
| C ABI / core change | `engineering/core_module_design.md` → `engineering/api.md` |
| Wrapper change | `engineering/core_module_design.md` (module boundary) → `engineering/solution.md` §wrappers |
| Binary / distribution change | `engineering/binary-distribution.md` |
| Architecture change | `engineering/solution.md` → `engineering/core_module_design.md` — do NOT change architecture without reading both |


## Behavioral Guidelines

### 1. Think Before Coding
*Don't assume. Don't hide confusion. Surface tradeoffs.*

- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity First
*Minimum code that solves the problem. Nothing speculative.*

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

### 3. Surgical Changes
*Touch only what you must. Clean up only your own mess.*

- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it — don't delete it.
- Remove imports/variables/functions that YOUR changes made unused.
- Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution
*Define success criteria. Loop until verified.*

- Transform tasks into verifiable goals with success criteria.
- For multi-step tasks, state a brief plan with verification checks.
- Strong success criteria let you loop independently.

### 5. Document First, Then Implement
*Keep docs and code in sync. Docs lead, code follows.*

- This is an SDK with authored docs in the draft (`docs/engineering`, `docs/production`). Update the relevant design doc before writing implementation.
- After implementation, verify the doc still matches the result. Fix any drift immediately.
- If docs and code contradict, treat it as a bug.

### 8. CLAUDE.md is a Pointer, AGENTS.md is the Source of Truth
*Cross-agent guidelines live in one file. Claude Code is forced to read it via CLAUDE.md.*

- All guidelines, rules, and quality bar live in THIS file; `CLAUDE.md` only points here.


## Editing Rules

- Run the relevant tests after changes (see README "Building & packaging" and `test/`).
- Do not modify generated files directly (skeleton, package scaffolding).
- Preserve existing code style.
- Core languages: `cpp` (core) plus the thin wrappers `dart`/`python`/`rust`/`go`/`node`/
  `js-lite`/`swift`/`java` (the `objc` wrapper directory was removed — Swift covers Apple
  platforms). Every one of them is a **declared** `--lang` value / published artifact
  (`scripts/build.py` `LANGS`); since plan §7 P5-D `swift` ships the `swift-any` SwiftPM
  source package and `java` the compiled `java-any` jar, so `UNDELIVERABLE_LANGS` is empty.
  The record still exists and is enforced: `check_binding_coverage()` fails
  `build` / `test` / `package` / `publish` on any binding that is neither declared nor
  recorded — **including a `wrappers/` directory that holds source but no manifest file** —
  so a new wrapper cannot ship unnoticed. Its regression suite is
  `test/scripts/test_binding_coverage.py`, which runs as part of `build.py test`; keep it
  passing when you touch that gate.
- **External binary dependencies** — see
  [Consuming a Kylin SDK](#consuming-a-kylin-sdk-external-binary-dependency). The
  `consume-kylin-sdk` skill flow is the **ONLY** sanctioned way to consume KylinMask
  in this repo; every other route is wrong and must not be introduced.


## Quality Bar

- All core + wrapper tests pass.
- Lint clean (core has no wrapper includes; wrappers have no OCR reimplementation).
- Public C ABI signatures are stable — do not break existing `kylin_cls_*` / `kylin_det_*` / `kylin_rec_*` / `kylin_ocr_*` symbols without updating `engineering/api.md` and bumping the version per `engineering/binary-distribution.md`.


## Test Automation Layout (MANDATORY)

All committed test cases, fixtures, and test helpers MUST live under the
top-level `test/` tree. Keep the peer suites `unit/`, `integration/`, `e2e/`,
`performance/`, `fixtures/`, and `tools/` under `test/`, with `test/README.md`
as the suite map and one runner entry per suite. A missing suite is valid only
with a written reason in `test/README.md`. Do NOT create or keep a second
top-level `tests/` tree beside `test/`, even when a language's native tooling
discovers cases there — route discovery through the repo's single build/test
entrypoint documented in PART 2. If PART 2 declares no entry yet, flag the gap
and do not invent a second `tests/` tree.
Passing `check_test_layout.py` is not sufficient proof when a top-level `tests/`
exists; the canonical tree and its suite map are the contract.

This rule supersedes any `native-convention exception` in the referenced
guideline for source repos; aligning the checker and guideline is a separate
follow-up.

Reference: `repo-skeleton-creator` Test Automation Layout;
`KylinLab.OPC.Engineering/guidelines/test-folder-compliance.md`.


## Runtime & Temp Files (MANDATORY)

Any runtime-generated artifact (debug screenshots, logs, downloaded model fixtures,
sync/mirror scratch dirs, test temp output) MUST be written to the **system temp
folder**, NEVER into the repository tree. Use `$TMPDIR` (macOS/Linux, fallback
`/tmp`) or `$TEMP` (Windows). Prefer a repo-scoped subdir such as
`$TMPDIR/KylinOCR/<purpose>/` so artifacts stay isolated and cleanable, and never
`git add` them.


## Secrets In Config / Env Files (MANDATORY)

When the user supplies a config or env file containing secrets, never expose those
values in the chat session or as command-line arguments. Load them into the process
environment at runtime and use them silently; keep `.env` / credential files
gitignored and never commit them.

<!-- ────────────────────────────────────────────────────────────────────────
     END OF PART 1 — STANDARD
     ──────────────────────────────────────────────────────────────────────── -->

<!-- ════════════════════════════════════════════════════════════════════════
     PART 2 — REPO-SPECIFIC GUIDELINES
     Owned by the repo maintainer. Add repo-specific rules below this line.
     You may freely edit here; try to keep PART 1 untouched.
     ════════════════════════════════════════════════════════════════════════ -->

## Architecture Constraints (SDK)

- **core/ MUST stay standalone** — it must NOT import or depend on any wrapper framework (C ABI / prebuilt library only). This is a hard lint + AGENTS constraint.
- **wrappers/ are thin bindings only** — channel registration + delegation to core/. Do NOT reimplement OCR logic in a wrapper.
- **build/ is the single output root** (app-release-build-script-creator contract, Engine §4): all module build outputs redirect here as `build/<platform>/<config>/{gen,obj,lib,bin,stage,test,pkg}`; the delivery-ready artifacts are collected into `build/dist/`. `scripts/build.py` is the ONLY build entry point (five required subcommands: `build`/`test`/`clean`/`package`/`publish`, plus the optional `deps` lock-verified restore entry); there is no `scripts/package.sh`, no `tools/` variant and no second top-level `dist/`, `out/`, `target/` or `bin/` root — the artifact-root rules in `.gitignore` are anchored `/build/` (plus `/vendor/` for the pulled binary dependency), with toolchain-entity dirs of the wrapper packages (Flutter/Maven output) ignored separately. Do not scatter build output in source dirs.
- **test/ is centralized** (core + wrappers layered) — not scattered per wrapper.
- **docs/ is a pointer only** — do NOT add standalone `.md` files under `docs/` except `docs/references.md`. Author docs in the draft; they surface here via the `docs/engineering` / `docs/production` junctions.
- Do **NOT** reorganize/rename/flatten this generated tree.


## Consuming a Kylin SDK (external binary dependency)

**The one and only correct method** for consuming any Kylin-series SDK binary
(KylinMask, KylinLogger, LianXia, …) is the **`consume-kylin-sdk` skill** flow:
declare the dependency in `kylinartifacts.json`, then materialize it through this
repo's thin pull wrapper → `kyart install` (the `artifact-cli` contract name; one
binary source, never built from source here). Build and runtime resolve it from
the committed module contract and the app-owned stage, never from a
module-location env var. When a task involves consuming a Kylin SDK, load that
skill and follow it.

This section records only THIS REPO's specifics and is not a substitute for the
skill. The authoritative procedure is:
`KylinLab.OPC/KylinAgents/agents/full-stack-software-engineer/skills/consume-kylin-sdk/SKILL.md`
(backed by the knowledge docs `kylin-sdk-architecture.md` and
`unified-build-publish-engine.md`).

Every other route is **WRONG** — never introduce one, and correct it if found:

- Cloning the KylinArtifacts git repo to grab a binary. (The one legitimate clone
  is the pull wrapper provisioning the `kyart` tooling itself into
  `build/.cache/kylinartifacts`, which is the CLI, not the artifact.)
- `curl`/`wget` of a GitHub/Gitee release asset, or hand-copying a
  `.so`/`.dylib`/`.dll` into the tree.
- Vendoring or building the SDK from source — red line: **only** the published
  binary is ever consumed, and it is never committed.
- Calling `pull.py` / `publish.py` / `clean.py` directly — `kyart` is the single
  entry point.
- Hardcoding an absolute library path — the package root is recorded in
  `configs/module-contract.json` and staged into the app-owned bundle.
- Writing into the store tree or re-implementing sha256 verification — that
  fail-closed check is built into kyart.
- A pure-language fallback when the native core is missing: that is a hard error,
  never a cue to reimplement the SDK's behavior in Dart/Python.

### This repo's one dependency: KylinMask

The C++ unified logger (`core/local/common/src/kylin_log.cpp`) links the published
KylinMask cdylib for sink-level redaction (migration plan M13, user-approved
2026-09-02). Its deny-list is single-sourced from KylinMask's logger-v1 profile —
do NOT reintroduce local redaction key copies.

- **Intent** — the committed `kylinartifacts.json` (product `kylinmask`), holding
  direct dependencies only.
- **Record** — the committed `kylinartifacts.lock` holds the resolved closure
  (version + verified sha256 per entry). `kyart install` REWRITES it from the
  manifest every run, so it becomes authoritative only under `--frozen`; a
  single-platform CI that wants both `--frozen` and "latest" must periodically
  refresh and commit the lock.
- **Materialize** — `python3 scripts/pull-kylinmask.py` (dev) or the same script
  with `--frozen` (single-platform CI) → `kyart install` → the gitignored
  `vendor/kylinmask/`, sha256-verified by kyart.
- **Load / build** — `scripts/build.py` takes the vendor root from the committed
  manifest/default (`--kylinmask-dir` overrides it) and forwards `-DKYLINMASK_ROOT=`
  to CMake. The module contract stages the native slice into `stage/lib`; no
  module-location env var is read. This is core-only consumption: no language
  wrapper slot is declared.

Rules:

- **Version policy** — omit `version` for the LATEST published release (kyart
  resolves it from the remote manifest and records it in the lock); add a
  `v`-prefixed pin (e.g. `v0.1.0-rc4`) only when explicitly asked. Never write
  your own version lookup (no manifest fetch, no `git ls-remote`, no literal
  `"latest"`), and never hardcode a version default in the pull wrapper. "Latest"
  is never silent — report what the lock resolved to.
- **Closure** — declare only what this repo uses directly. A package's own runtime
  requirements come from its in-package `<product>.json` and are resolved
  recursively by `kyart install`; hand-adding a transitive hop to
  `kylinartifacts.json` turns a closure edge into a second, drifting declaration.
- **Upgrading** — `kyart update kylinmask`, which also DROPS an existing pin. To
  keep a pin, bump `version` in `kylinartifacts.json` and re-run the pull wrapper.
- Never commit the binary itself — only `kylinartifacts.json` + `.lock`
  (`vendor/` is gitignored).
- The store is **private**, so the pull needs credentials: the tooling reads
  `GITHUB_TOKEN` (GitHub-mirror assets) and `GITEE_TOKEN` (Gitee primary), while the
  fleet's secrets are `GH_CI_PUBLIC_TOKEN` / `GITEE_RELEASE_TOKEN`. Every workflow step
  that touches the store declares those secrets via `from_secret` and maps them in its
  own command — a step runs with a repointed `HOME`, so an unmapped credential degrades
  to an anonymous request the mirror answers with `release not found`.
- Because the core LINKS KylinMask, a missing package is `skip [lang]` locally and a
  **hard failure under `--strict`** (`_missing_core_dep()`): a green CI run must never
  hide a missing native core.
- Other platform packaging (Android JNI per-ABI `.so`, iOS/macOS) must ship the
  KylinMask native library and is tracked as a follow-up.


## Runtime Dependencies (Toolchain)

This SDK ships Dart/Flutter and Python wrappers + example packages. The toolchain
needed to lint and test them locally is installed and shared across projects:

- **Android NDK / CMake pin**: the Kotlin wrapper (`wrappers/kotlin/build.gradle`) pins
  `ndkVersion "28.2.13676358"` and `externalNativeBuild.cmake.version '3.28.3'`. Both are
  NDK-native build inputs rather than lint/test dependencies, so change them only together
  with the shared inventory (`KylinLab.OPC/KylinAgents/user-config/dev-tools-info.md` §2.6 / §2.10).
- **Flutter SDK**: `~/dev-tools/flutter-3.47.2` (Flutter 3.47.2, Dart 3.13.2) — the single
  canonical install on this host and on the Windows builder. Satisfies the
  package constraints `sdk: ^3.5.0` / `flutter: >=3.24.0`. Note: mirror-resolved
  transitive deps (e.g. `ffi 2.2.0`, `vm_service 15.3.0`, `test_api 0.7.11`) raise
  the *effective* minimum to Dart ≥3.10 for `wrappers/dart`, and ≥3.7 for
  `examples/dart_with_core`; the installed 3.13.2 SDK satisfies all of them.
- On a fresh shell it is already on `PATH` via the block added to `~/.zshrc`
  (plain `flutter` command). HarmonyOS builds use the separate `flutter_ohos()`
  shell function (OpenHarmony fork at `~/dev-tools/flutter_ohos`); never mix the two
  for the same build.
- Upstream `storage.googleapis.com` is unreachable in this environment, so pub/
  engine fetches use the China mirror via env vars exported in `~/.zshrc`:
  `PUB_HOSTED_URL=https://pub.flutter-io.cn` and
  `FLUTTER_STORAGE_BASE_URL=https://storage.flutter-io.cn`.
- Lint/test the Dart packages from each package dir:
  - `wrappers/dart` → `flutter analyze` + `flutter test`
  - `examples/dart_with_core` → `flutter analyze` (no `test/` dir)
- `flutter --version` prints a harmless `github.com` fetch error (the mirror SDK
  keeps a `.git` pointing upstream); `analyze`/`test` are unaffected.
- `flutter build ios/android` additionally needs Xcode / Android SDK — not
  required for `analyze`/`test`.
- Lint/test the declared Python binding at `wrappers/python` (a pure-`ctypes`
  package — no build step, no compiled extension) through the build script:
  `python3 scripts/build.py test --lang python --platform any`. It reports the
  structural tier (compile + import) and runs the ABI smoke when the app-owned
  stage passed via `--lib-dir` holds `libkylin_ocr.*`; no module-location env var
  is required.


## Build script dev subcommand (`sdk` form)

KylinOCR is a multi-language engine/SDK library, so `dev` (ScriptContract §2.6)
builds the engine (debug) and ends at the staged-artifact banner; the in-repo demos
are compiled by hand against the staged headers/libs, so `DEV_PLAN.launch` is
`None` by declaration. `dev --dry-run` prints the plan with zero side effects.
Routine verification also runs through `python3 scripts/build.py test`.

## Unified Build

- Single entrypoint: `python3 scripts/build.py build` — run it from the repo root; do
  not hand-run the language toolchain per sub-project.

- CI parity: use the same script entrypoint CI calls in `.github/workflows/ci.yml` (and
  `release.yml` for release-shaped builds). CI adds its own selectors/flags (`--lang`,
  `--platform`, `--version`, `--strict`) — the shared part is the script and the build
  steps inside it, so changing those means changing both.

- Release-shaped build: `python3 scripts/build.py build` followed by
  `python3 scripts/build.py package`, as `release.yml` invokes them.

- Output lands in `build/` (the single artifact root, gitignored). Never `git add`
  build artifacts.

## SDK / Tool Detection & Install

- Required for `build`: the toolchains of the languages declared in `LANGS`
  (`scripts/build.py`) that COMPILE — `cpp`, `dart`, `python`, and `java` (JDK 22+). The
  `-any` source packages (`rust`, `go`, `node`, `js-lite`, `swift`) still assemble without
  their compiler (their validators skip loudly). A bare `build` builds all of them — narrow
  it with `--lang <language>`.

  External CLIs must resolve on `$PATH` (Windows `%PATH%`) at runtime, never via a
  hardcoded absolute path.

- Detect before build: `scripts/build.py` probes the toolchain of every language it is
  about to build and reports what is missing; without `--strict` it skips the affected
  language, so treat a `skip [lang]` line as a failure. There is no `doctor` subcommand.

- Install: language toolchains via the platform package manager / version manager;
  anything installed by hand goes to `~/dev-tools/<tool>-<version>` (one canonical
  version per tool — see the `dev-tools-policy` skill).
