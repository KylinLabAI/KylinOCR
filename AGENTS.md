# AGENTS.md — KylinOCR

Behavioral guidelines and repo instructions for AI agents working in this SDK repo.

> Behavioral guidelines adapted from Karpathy's CLAUDE.md template.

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

## Architecture Constraints (SDK)

- **core/ MUST stay standalone** — it must NOT import or depend on any wrapper framework (C ABI / prebuilt library only). This is a hard lint + AGENTS constraint.
- **wrappers/ are thin bindings only** — channel registration + delegation to core/. Do NOT reimplement OCR logic in a wrapper.
- **build/ is the single output root** (app-release-build-script-creator contract, Engine §4): all module build outputs redirect here as `build/<platform>/<config>/{gen,obj,lib,bin,stage,test,pkg}`; the delivery-ready artifacts are collected into `build/dist/`. `scripts/build.py` is the ONLY build entry point (5 subcommands: `build`/`test`/`clean`/`package`/`publish`); there is no `scripts/package.sh`, no `tools/` variant and no second top-level `dist/`, `out/`, `target/` or `bin/` root — the artifact-root rules in `.gitignore` are anchored `/build/` (plus `/vendor/` for the pulled binary dependency), with toolchain-entity dirs of the wrapper packages (Flutter/Maven output) ignored separately. Do not scatter build output in source dirs.
- **test/ is centralized** (core + wrappers layered) — not scattered per wrapper.
- **docs/ is a pointer only** — do NOT add standalone `.md` files under `docs/` except `docs/references.md`. Author docs in the draft; they surface here via the `docs/engineering` / `docs/production` junctions.
- Do **NOT** reorganize/rename/flatten this generated tree.

## Editing Rules

- Run the relevant tests after changes (see README "Building & packaging" and `test/`).
- Do not modify generated files directly (skeleton, package scaffolding).
- Preserve existing code style.
- Core languages: `cpp` (core) plus the thin wrappers `dart`/`python`/`swift`/`java`
  (`objc` is removed; see `wrappers/README.md`). Of these, only `cpp`, `dart` and `python`
  are **declared** `--lang` values / published artifacts (`scripts/build.py` `LANGS`);
  `swift` and `java` are source-consumed bindings — see the recorded gap in
  `scripts/README.md`.
- **Sanctioned external dependency exception**: the C++ unified logger
  (`core/local/common/src/kylin_log.cpp`) links the **KylinMask C++ SDK** for
  sink-level redaction (migration plan M13, user-approved 2026-09-02). The
  deny-list is single-sourced from KylinMask's logger-v1 profile — do NOT
  reintroduce local redaction key copies. The dependency is DECLARED in
  `kylinartifacts.json` (product `kylinmask`, version pinned there) and
  materialized by `scripts/pull-kylinmask.py` (`kyart install` → the gitignored
  `vendor/kylinmask/`, sha256-verified by kyart); `kylinartifacts.lock` is
  committed. Build/link via `KYLINMASK_DIR` (the consume-kylin-sdk contract name)
  or `KYLINMASK_ROOT` (this repo's CMake spelling) — never by cloning the
  KylinArtifacts git repo or vendoring KylinMask source.
  The store is **private**, so the pull needs credentials: the tooling reads
  `GITHUB_TOKEN` (GitHub-mirror assets) and `GITEE_TOKEN` (Gitee primary), while the
  fleet's secrets are `GH_CI_PUBLIC_TOKEN` / `GITEE_RELEASE_TOKEN`. Every workflow step
  that touches the store declares those secrets via `from_secret` and maps them in its
  own command — a step runs with a repointed `HOME`, so an unmapped credential degrades
  to an anonymous request the mirror answers with `release not found`.
  Because the core LINKS KylinMask, a missing package is `skip [lang]` locally and a
  **hard failure under `--strict`** (`_missing_core_dep()`): a green CI run must never
  hide a missing native core.
  Other platform packaging (Android JNI per-ABI `.so`, iOS/macOS) must ship the
  KylinMask native library and is tracked as a follow-up.

## Quality Bar

- All core + wrapper tests pass.
- Lint clean (core has no wrapper includes; wrappers have no OCR reimplementation).
- Public C ABI signatures are stable — do not break existing `kylin_cls_*` / `kylin_det_*` / `kylin_rec_*` / `kylin_ocr_*` symbols without updating `engineering/api.md` and bumping the version per `engineering/binary-distribution.md`.

## Runtime & Temp Files (MANDATORY)

Any runtime-generated artifact (debug screenshots, logs, downloaded model fixtures,
sync/mirror scratch dirs, test temp output) MUST be written to the **system temp
folder**, NEVER into the repository tree. Use `$TMPDIR` (macOS/Linux, fallback
`/tmp`) or `$TEMP` (Windows). Prefer a repo-scoped subdir such as
`$TMPDIR/KylinOCR/<purpose>/` so artifacts stay isolated and cleanable, and never
`git add` them.

## Runtime Dependencies (Toolchain)

This SDK ships Dart/Flutter and Python wrappers + example packages. The toolchain
needed to lint and test them locally is installed and shared across projects:

- **Flutter SDK**: `~/tool/flutter` (Flutter 3.44.7, Dart 3.12.2). Satisfies the
  package constraints `sdk: ^3.5.0` / `flutter: >=3.24.0`. Note: mirror-resolved
  transitive deps (e.g. `ffi 2.2.0`, `vm_service 15.3.0`, `test_api 0.7.11`) raise
  the *effective* minimum to Dart ≥3.10 for `wrappers/dart` and
  `examples/dart_with_wrapper`, and ≥3.7 for `examples/dart_with_core`; the
  installed 3.12.2 SDK satisfies all of them.
- On a fresh shell it is already on `PATH` via the block added to `~/.zshrc`
  (plain `flutter` command). HarmonyOS builds use the separate `flutter_ohos()`
  shell function (OpenHarmony fork at `~/tool/flutter_ohos`); never mix the two
  for the same build.
- Upstream `storage.googleapis.com` is unreachable in this environment, so pub/
  engine fetches use the China mirror via env vars exported in `~/.zshrc`:
  `PUB_HOSTED_URL=https://pub.flutter-io.cn` and
  `FLUTTER_STORAGE_BASE_URL=https://storage.flutter-io.cn`.
- Lint/test the Dart packages from each package dir:
  - `wrappers/dart` → `flutter analyze` + `flutter test`
  - `examples/dart_with_wrapper` → `flutter analyze` + `flutter test`
  - `examples/dart_with_core` → `flutter analyze` (no `test/` dir)
- `flutter --version` prints a harmless `github.com` fetch error (the mirror SDK
  keeps a `.git` pointing upstream); `analyze`/`test` are unaffected.
- `flutter build ios/android` additionally needs Xcode / Android SDK — not
  required for `analyze`/`test`.
- Lint/test the declared Python binding at `wrappers/python` (a pure-`ctypes`
  package — no build step, no compiled extension) through the build script:
  `python3 scripts/build.py test --lang python --platform any`. It reports the
  structural tier (compile + import) unless `KYLIN_OCR_LIB_DIR` points at a
  directory holding `libkylin_ocr.*`, in which case it also runs the ABI smoke.

## Build script: optional `dev` subcommand

`scripts/build.py dev` is the local dev / hot-reload loop (ScriptContract section 2.6).
Route the dev loop through it instead of running a bare `npm run dev` / `flutter run` /
`cargo run`. It is currently a placeholder and fails loudly until the repo fills in its
`cmd_dev` / `run_step` dev phase.
