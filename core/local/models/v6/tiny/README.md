# PP-OCRv6 tiny — desktop and mobile tier assets

Official PaddlePaddle ONNX inference assets for the `v6Tiny` plugin. The tier
label `1.5M` is the vendor parameter count; the pinned on-disk payload is
6,270,385 bytes (det + rec + dictionary). The earlier ~1.5 MB budget estimate
was a parameter-count reading, not a byte measurement; the official pinned
bytes are the mobile payload of record.

## Provenance

| File | Upstream source | Upstream revision |
|---|---|---|
| `det.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_tiny_det_onnx/resolve/main/inference.onnx` | `2ba1506c0380b8f0b03dd142459aac66d4421f6c` |
| `rec.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_tiny_rec_onnx/resolve/main/inference.onnx` | `2612ab37152ae0a677521bae4e1e3d4fb4cf7c30` |
| `det.inference.yml` | same det repository, `inference.yml` | as above |
| `rec.inference.yml` | same rec repository, `inference.yml` | as above |
| `ppocr_keys_v6.txt` | `PostProcess.character_dict` from `rec.inference.yml`, one entry per line, UTF-8 | as above |

License: Apache-2.0 (official PaddlePaddle model cards). The binaries are
unmodified; only the file names and the dictionary extraction differ from the
upstream layout. The reachable `hf-mirror.com` endpoint was used for transfer;
the repositories and commit revisions above are the upstream originals.

## SHA-256 pins

| File | Bytes | SHA-256 |
|---|---:|---|
| `det.onnx` | 1,780,590 | `193bab7a04fca699a6c82e6abb5b81bdb28177f0abd4062552b04908dafb19f8` |
| `rec.onnx` | 4,462,639 | `9ef676d6ed3c88256a2d92c640c44f25b0c40947e111b14b8be8f594091563e6` |
| `det.inference.yml` | 883 | `3ac018be6f97499a08faa3bbdeb33640968d9307f6736d152902747a9f259593` |
| `rec.inference.yml` | 55,571 | `66170210bad538e83fff3c4a3867e547d6bf20b50d64b20347c4b913f3034ea1` |
| `ppocr_keys_v6.txt` | 27,156 | `c5cbe34ef40c29c4df07ed012bf96569cb69a2d2a01a07027e9f13cb832bd9cd` |

The LF byte layout of the dictionary and both inference YAML files is part of
these pins. `core/local/models/.gitattributes` marks those assets `-text` so a
Windows checkout with `core.autocrlf=true` preserves the hashed bytes.

## Constants derived from the official configs

- det: ImageNet mean/std, BGR, `thresh=0.2`, `box_thresh=0.4`,
  `unclip_ratio=1.4`, `max_candidates=3000`; input `[1,3,H,W]` with a dynamic
  long side.
- rec: BGR, `image_shape=[3,48,320]`, `CTCHead` inference; output width is
  dynamic with 6,906 logits. The dictionary has 6,904 characters and the
  native CTC decoder inserts the blank token at index 0, so the remaining slots
  are outside the decoder's consumed range. Upstream documentation does not
  define those extra slots; they are not interpreted by this SDK.
- Direction classification: PP-OCRv6 uses optional, separate orientation
  modules; this plugin declares no orientation capability and does not inherit
  the v2 cls model used by the v4 baseline.
- The native core currently applies its shared v4 det post-processing values.
  Making det post-processing constants caller-configurable per plugin remains a
  follow-up.

## Local Windows E2E evidence (2026-11-29)

Native facade build and conformance harness, `regression` case list,
`localAi/ppocr-v6-tiny`: PASS against `test/runners/golden.json`. The golden
pins determinism only; its recorded text is the engine's raw output on the
fixture, not a quality signal. The case picks `medicine_0003.01` (seed 0), so
export that image as a PNG first and pass it through `--fixtures`. The runner
preloads the canonical ORT 1.28.0 DLL to avoid the Windows system 1.17.1 DLL.

## Mobile bundle contract (2026-11-30)

`build.py package` stages the same pinned `det.onnx`, `rec.onnx` and
`ppocr_keys_v6.txt` into every platform binding:

| Platform asset | Bundle path |
|---|---|
| Android AAR | `assets/models/v6/tiny/` |
| iOS core asset | `models/v6/tiny/` |
| OHOS HAR | `src/main/resources/rawfile/models/v6/tiny/` |

The Dart wrapper's `resolveBundledTinyModelRoot(bundleRoot, platformFamily)` and
`resolveBundledTinyStage(...)` resolve those files from a caller-supplied bundle
root without an environment variable. The platform families are declared in
`models.manifest` and pinned by `test/scripts/test_mobile_package.py`, so an
unpinned or drifted copy fails the package instead of shipping silently.
