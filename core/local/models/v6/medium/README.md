# PP-OCRv6 medium — desktop tier assets

Official PaddlePaddle ONNX inference assets for the `v6Medium` desktop plugin.
The tier label `34.5M` is the vendor parameter count; the pinned on-disk payload
is 138,662,763 bytes (det + rec + dictionary).

## Provenance

| File | Upstream source | Upstream revision |
|---|---|---|
| `det.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_det_onnx/resolve/main/inference.onnx` | `61323801669c338b7891481ec7bac61ce31b576a` |
| `rec.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_rec_onnx/resolve/main/inference.onnx` | `50c7eacafc52fa7bcf4194e8cd08e46f8558504b` |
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
| `det.onnx` | 62,032,837 | `eb13b44b25bb36f89528b68720af8a61d9cf381176107f465db1757b65d086e1` |
| `rec.onnx` | 76,554,979 | `9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba` |
| `det.inference.yml` | 886 | `7298d5ead546584af2504d03355f881ac7a7bc0eb1e282d3e159277c1d0af871` |
| `rec.inference.yml` | 150,580 | `991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129` |
| `ppocr_keys_v6.txt` | 74,947 | `b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d` |

The LF byte layout of the dictionary and both inference YAML files is part of
these pins. `core/local/models/.gitattributes` marks those assets `-text` so a
Windows checkout with `core.autocrlf=true` preserves the hashed bytes.

## Constants derived from the official configs

- det: ImageNet mean/std, BGR, `thresh=0.2`, `box_thresh=0.45`,
  `unclip_ratio=1.4`, `max_candidates=3000`; input `[1,3,H,W]` with a dynamic
  long side.
- rec: BGR, `image_shape=[3,48,320]`, `CTCHead` inference; output width is
  dynamic with 18,710 logits. The dictionary has 18,708 characters and the
  native CTC decoder inserts the blank token at index 0, so the remaining logit
  is outside the decoder's consumed range. Upstream documentation does not
  define that extra slot; it is not interpreted by this SDK.
- Direction classification: PP-OCRv6 uses optional, separate orientation
  modules; this plugin declares no orientation capability and does not inherit
  the v2 cls model used by the v4 baseline.
- The native core currently applies its shared v4 det post-processing values.
  Making det post-processing constants caller-configurable per plugin remains a
  follow-up.

## Local Windows E2E evidence (2026-11-29)

Native facade build and conformance harness, `regression` case list,
`localAi/ppocr-v6-medium`: PASS against `test/runners/golden.json`. The golden
pins determinism only; its recorded text is the engine's raw output on the
fixture, not a quality signal. The case picks `medicine_0003.01` (seed 0), so
export that image as a PNG first and pass it through `--fixtures`. The runner
preloads the canonical ORT 1.28.0 DLL to avoid the Windows system 1.17.1 DLL.
