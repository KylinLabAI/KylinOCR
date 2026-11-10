# include/ — C ABI public headers (entry point)

This directory is the **documented entry point** for the SDK's public C ABI. The
canonical header sources live under `core/local` and are mirrored here by
convention:

| Canonical source | Public ABI |
|------------------|-----------|
| `core/local/common/include/kylin_abi.h` | frozen ABI contract: `KYLIN_ABI_VERSION_MAJOR`, versioning/threading/NULL/string rules — header-only |
| `core/local/common/include/kylin_image.h` | image ops (resize, `rotate_180`, crop) — header-only |
| `core/local/common/include/kylin_geometry.h` | DB postprocessing helpers — header-only |
| `core/local/common/include/kylin_log.h` | logger redaction API |
| `core/local/RotationDetect/PaddleDetect/cls/include/kylin_cls.h` | direction classification |
| `core/local/OCR/PaddleOCR/det/include/kylin_det.h` | text detection (4-point boxes) |
| `core/local/OCR/PaddleOCR/rec/include/kylin_rec.h` | text recognition (CTC decode) |
| `core/local/OCR/PaddleOCR/include/kylin_ocr.h` | combined det+rec pipeline + `kylin_image_rotate180` |

The same headers are staged (via `cmake --install`) under the per-target install
prefix `build/<platform>/<config>/stage/include/kylin/{cls,ocr,det,rec}/...` by
`scripts/build.py`, and `package` collects that prefix's `lib/` + `include/` into
the delivery staging root `build/dist/`.

Per `kylin-sdk-architecture.md` §2.2 the ABI is **stable / additive-only**:
- passes only opaque handles, POD structs, `int` error codes, and
  UTF-8 strings carried with an explicit `text_len` (no NUL dependence);
- never throws across the boundary;
- detailed errors are retrievable via `kylin_*_last_error_message()`, clearable
  via `kylin_*_reset_last_error()`;
- the ABI major is introspectable at runtime via `kylin_*_abi_version()`;
  `KYLIN_ABI_VERSION_MAJOR` and the full versioning/threading/NULL/string
  contract are single-sourced in `core/local/common/include/kylin_abi.h`.

> Note: the authoritative header source of truth is `core/local/.../include/`.
> Keep this directory in sync (do not fork copies) so there is a single contract.
