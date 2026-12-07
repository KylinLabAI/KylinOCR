# PP-OCRv6 small — desktop tier assets

Official PaddlePaddle ONNX inference assets for the `v6Small` desktop plugin.

## Provenance

| File | Upstream source | Upstream revision |
|---|---|---|
| `det.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_small_det_onnx/resolve/main/inference.onnx` | `28fe5895c24fd108c19eb3e8479f4ab385fbfc62` |
| `rec.onnx` | `https://huggingface.co/PaddlePaddle/PP-OCRv6_small_rec_onnx/resolve/main/inference.onnx` | `b8f84f0b80c529de40b4fbb3544b84fa7233a513` |
| `det.inference.yml` | same det repository, `inference.yml` | as above |
| `rec.inference.yml` | same rec repository, `inference.yml` | as above |
| `ppocr_keys_v6.txt` | `PostProcess.character_dict` from `rec.inference.yml`, one entry per line, UTF-8 | as above |

License: Apache-2.0 (official PaddlePaddle model cards). These are unmodified
model binaries; only the file names and the dictionary extraction differ from
the upstream layout.

## SHA-256 pins

| File | Bytes | SHA-256 |
|---|---:|---|
| `det.onnx` | 9,880,512 | `d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e` |
| `rec.onnx` | 21,159,378 | `5435fd747c9e0efe15a96d0b378d5bd157e9492ed8fd80edf08f30d02fa24634` |
| `det.inference.yml` | 885 | `193f435274bf9f0b5f71a929bbfbcf148282df7e633b34e7c373e8f44741b516` |
| `rec.inference.yml` | 150,579 | `ab078671bb49f06228eadccd34f1bb501e157f7a047095ffb943ba81512c77d1` |
| `ppocr_keys_v6.txt` | 74,947 | `b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d` |

The LF byte layout of the v4 and v6 dictionaries and the two v6 inference YAML
files is part of these pins. `core/local/models/.gitattributes` marks those four
assets `-text` so a Windows checkout with `core.autocrlf=true` preserves the
hashed bytes instead of rewriting LF to CRLF; digest assertions stay fail-closed.

## Constants derived from the official configs

- det: ImageNet mean/std, BGR, `thresh=0.2`, `box_thresh=0.45`,
  `unclip_ratio=1.4`, `max_candidates=3000`; input `[1,3,H,W]` with a
  dynamic long side.
- rec: BGR, `image_shape=[3,48,320]`, `CTCHead` inference; output width is
  dynamic with 18,710 logits. The dictionary has 18,708 characters and the
  native CTC decoder inserts the blank token at index 0, so the remaining
  logit is outside the decoder's consumed range. Upstream documentation does
  not define that extra slot; it is not interpreted by this SDK.
- Direction classification: PP-OCRv6 uses optional, separate orientation
  modules; this plugin declares **no** orientation capability and does not
  inherit the v2 cls model used by the v4 baseline.

The native core currently applies its shared v4 det post-processing values.
The desktop tier was exercised against all three E2E fixtures with these
assets and produced comparable-or-better accuracy than the v4 baseline; see
the conformance report in the change description. Making det post-processing
constants caller-configurable per plugin remains a follow-up.

## Local Windows E2E evidence (2026-11-18)

- Native C++ sample, official v6 small weights through the SDK pipeline:
  `det` accuracy 0.9144 (47 blocks), `page` 0.9603 (48 blocks),
  `mri` 0.9904 (27 blocks) against the committed fixture labels.
- Conformance harness, `regression` case list, `localAi/ppocr-v6-small`: PASS against
  the provisioned `test/runners/golden.json` entry. The regression case list stays
  `RANDOM` (seed 0 picks `medicine_0003.01` over the committed performance set);
  export that image as a PNG first — the conformance decoder is stdlib PNG/PPM only —
  and point `--fixtures` at it:
  `python3 -c "from PIL import Image; Image.open('test/core/testfiles/performance/medicine_0003.01.jpg').convert('RGB').save('$TMPDIR/medicine_0003.01.png')"`
  then `conformance.py --cases regression --write-golden --fixtures "$TMPDIR"
  --models core/local/models --lib-dir <staged lib> --allow-non-approved`.
  Report summary `PASS=1, FAIL=0, SKIP=6, verdict=MEASURED`, exit 0. The golden pins
  determinism only — its recorded text is the engine's raw output on the fixture, not a
  quality signal. `v6Tiny` and `v6Medium`
  remain `SKIP-with-reason: tier assets are not provisioned or SHA-256 pinned`.
  If the dataset fixture set changes, the seed-0 pick moves and the golden goes
  `UNMEASURED` until it is re-captured (`conformance.py --write-golden --cases regression`).

Host note (Windows): a system-wide `C:\Windows\System32\onnxruntime.dll` (1.17.1)
can be picked before an app-local DLL by a Python-hosted process. Pass an
app-owned stage directory with `--lib-dir` when running
`test/runners/conformance.py` from Python on such a host, so the native core
sees the ABI version it was built against. The compiled C++ sample is unaffected
because its own folder carries the pinned DLL. `release_performance.py` and
`generate_hypotheses.py` preload that DLL from the same app-owned bundle used by
the facade — the staged `build/<platform>/<config>/stage/lib` or an installed
wrapper's `lib` directory — and register it with `os.add_dll_directory` before
engine creation. No module-location variable or host dev-tools default is
consulted; a missing DLL stops the runner with a named error.
