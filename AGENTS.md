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
- **dist/ is the single distribution root** — all module build outputs redirect here (`dist/packages/`, `dist/build/`, `dist/out/`). Do not scatter build output in source dirs.
- **test/ is centralized** (core + wrappers layered) — not scattered per wrapper.
- **docs/ is a pointer only** — do NOT add standalone `.md` files under `docs/` except `docs/references.md`. Author docs in the draft; they surface here via the `docs/engineering` / `docs/production` junctions.
- Do **NOT** reorganize/rename/flatten this generated tree.

## Editing Rules

- Run the relevant tests after changes (see README "Building & packaging" and `test/`).
- Do not modify generated files directly (skeleton, package scaffolding).
- Preserve existing code style.
- Core languages: `cpp` (core), `dart`/`java`/`swift`/`objc` (thin wrappers).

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
