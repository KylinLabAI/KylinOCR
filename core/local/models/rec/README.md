# rec model — text recognition (SVTR-LCNet)

## Required files

Place these files in the app's assets or native library directory:

| File | Source | Size |
|------|--------|------|
| `ch_PP-OCRv4_rec_infer.onnx` | PaddleOCR model zoo (converted to ONNX) | ~10.8 MB (measured 10,812,334 B) |
| `ppocr_keys_v1.txt` | PaddleOCR dictionary (6623 characters, UTF-8) | ~26 KB (measured 26,250 B) |

## Download & conversion

### Model (ONNX)

Download the PaddleOCR v4 rec model and convert to ONNX:

```bash
# Download the inference model
wget https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_rec_infer.tar
tar xf ch_PP-OCRv4_rec_infer.tar

# Convert to ONNX
pip install paddle2onnx
paddle2onnx \
  --model_dir ch_PP-OCRv4_rec_infer \
  --model_filename inference.pdmodel \
  --params_filename inference.pdiparams \
  --save_file ch_PP-OCRv4_rec_infer.onnx \
  --opset_version 11
```

The `ch_PP-OCRv4_rec_slim_infer.tar` variant is **not registered** by the SDK
today; this build only loads `ch_PP-OCRv4_rec_infer.onnx` unless a new model
profile is added.

> Provenance note: the ONNX file on disk is a local Paddle2ONNX conversion of
> the release archive above. Its SHA-256 has not been pinned or verified on any
> platform yet (see `solution.md` D-3); pin the archive you actually convert.

### Dictionary

The dictionary file `ppocr_keys_v1.txt` is included in the PaddleOCR repo:

```
https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/ppocr/utils/ppocr_keys_v1.txt
```

Each line contains one character (UTF-8). The rec engine automatically inserts
a CTC blank token at index 0 during `kylin_rec_create()`.

## Input / output spec

- **Input**: `[1, 3, 48, W]` — RGB image, height resized to 48, width preserved
  (aspect ratio, capped at 320), normalized with mean=0.5, std=0.5, CHW layout.
- **Output**: `[1, seq_len, num_classes]` where `seq_len ≈ W/4` and
  `num_classes ≈ 6624` (dict size + 1 blank).
- **Decoding**: CTC greedy — for each timestep, take argmax, skip blanks (index 0)
  and consecutive duplicate indices, then map remaining indices to dictionary
  characters.

## Character set

The Chinese dictionary (`ppocr_keys_v1.txt`) contains:
- 6623 characters: Chinese (Simplified + Traditional), English letters,
  digits, common punctuation, special symbols
- Plus 1 CTC blank (inserted automatically at index 0)

## Placement

| Platform | Location |
|----------|----------|
| Android | `app/src/main/assets/models/rec/ch_PP-OCRv4_rec_infer.onnx` + `ppocr_keys_v1.txt` |
| iOS | Bundle resources |
| macOS | Bundle resources |
| Windows | App install directory `models/rec/` |
| HarmonyOS NEXT | `resources/rawfile/models/rec/` |
