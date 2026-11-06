# cls model — direction classification

## Required files

Place these files in the app's assets or native library directory:

| File | Source | Size |
|------|--------|------|
| `ch_ppocr_mobile_v2.0_cls.onnx` | PaddleOCR model zoo (converted to ONNX) | ~0.6 MB (measured 571,423 B) |

## Download & conversion

### Option 1: PaddleOCR inference model (converted locally)

Download the PaddleOCR cls inference archive:
```
https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_cls_infer.tar
```

Then convert to ONNX using Paddle2ONNX:
```bash
pip install paddle2onnx
paddle2onnx \
  --model_dir ch_PP-OCRv4_cls_infer \
  --model_filename inference.pdmodel \
  --params_filename inference.pdiparams \
  --save_file ch_ppocr_mobile_v2.0_cls.onnx \
  --opset_version 11
```

### Option 2: Direct ONNX export

See [PaddleOCR export instructions](https://github.com/PaddlePaddle/PaddleOCR/blob/main/doc/doc_ch/PP-OCRv4/PP-OCRv4_introduction.md).

> Provenance note: the ONNX file on disk is a local Paddle2ONNX conversion of
> the release archive above. Its SHA-256 has not been pinned or verified on any
> platform yet (see `solution.md` D-3); pin the archive you actually convert.

## Input / output spec

- **Input**: `[1, 3, 48, 192]` — RGB image, resized to 48×192, normalized
  with mean=0.5, std=0.5, CHW layout.
- **Output**: `[1, 2]` — argmax gives the class:
  - 0 → 0° (upright, no rotation needed)
  - 1 → 180° (upside-down, rotate 180°)

## Placement

| Platform | Location |
|----------|----------|
| Android | `app/src/main/assets/models/cls/ch_ppocr_mobile_v2.0_cls.onnx` |
| iOS | Bundle resources (copy to Framework) |
| macOS | Bundle resources |
| Windows | App install directory `models/cls/` |
| HarmonyOS NEXT | `resources/rawfile/models/cls/` |
