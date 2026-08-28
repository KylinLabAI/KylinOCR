# Documentation References

> This file is a **mandatory pointer**. It is the only doc that lives directly in
> the SDK repo's `docs/`; all authored documentation lives in the draft and is
> surfaced here via the `docs/engineering` and `docs/production` junctions.

## ⚠️ Prerequisite — clone the centralized doc repo first

`docs/engineering` and `docs/production` are **junctions** (Windows directory
redirects; symlinks on macOS/Linux) into the centralized document repo
`kylin_app` (Gitee: `KylinLab/kylin_app`) and are NOT committed to this repo
(see `.gitignore`). If you haven't cloned it, the junctions are broken.

```bash
git clone https://gitee.com/KylinLab/kylin_app $KYLIN_APP_DIR
```

Verify (macOS/Linux):
```bash
readlink -f docs/engineering   # -> .../kylin_app/draft/KylinOCR/docs/engineering
readlink -f docs/production    # -> .../kylin_app/draft/KylinOCR/docs/production
```
On Windows the junctions point at `kylin_app/draft/KylinOCR/docs/{engineering,production}`.

This is an SDK repository. Its human-authored documentation is maintained in the
product draft, not in this repo, to keep a single source of truth:

- **Draft (canonical source):** `kylin_app/draft/KylinOCR/docs/`
  - `engineering/` — architecture, API, PRD, module design, binary distribution
  - `production/` — product introduction, release channels, deployment

Junctions in this repo (machine-specific, gitignored):

- `docs/engineering` → `kylin_app/draft/KylinOCR/docs/engineering`
- `docs/production` → `kylin_app/draft/KylinOCR/docs/production`

## Quick links

- [docs/engineering/](docs/engineering/) (junction)
- [docs/production/](docs/production/) (junction)
- [Draft engineering docs](../../kylin_app/draft/KylinOCR/docs/engineering/)
- [Draft production docs](../../kylin_app/draft/KylinOCR/docs/production/)

> Do not add standalone `.md` files under `docs/` other than this `references.md`.
> Author docs in the draft; they appear here through the junctions.
