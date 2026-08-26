# det model — text detection (DB — Differentiable Binarization)

## Required files

Place these files in the app's assets or native library directory:

| File | Source | Size |
|------|--------|------|
| `ch_PP-OCRv4_det_infer.onnx` | PaddleOCR model zoo (converted to ONNX) | ~4.5 MB |

## Download & conversion

### Model (ONNX)

Download the PaddleOCR v4 det model and convert to ONNX:

```bash
# Download the inference model
wget https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_det_infer.tar
tar xf ch_PP-OCRv4_det_infer.tar

# Convert to ONNX
pip install paddle2onnx
paddle2onnx \
  --model_dir ch_PP-OCRv4_det_infer \
  --model_filename inference.pdmodel \
  --params_filename inference.pdiparams \
  --save_file ch_PP-OCRv4_det_infer.onnx \
  --opset_version 11
```

For a smaller model (mobile), use `ch_PP-OCRv4_det_slim_infer.tar`.

## Input / output spec

- **Input**: `[1, 3, H, W]` — RGB image, resized so the long side ≤ 960,
  padded to a multiple of 32, normalized with ImageNet mean/std, CHW layout.
  - Mean: `[0.485, 0.456, 0.406]`
  - Std:  `[0.229, 0.224, 0.225]`
- **Output**: `[1, 1, H/4, W/4]` — segmentation map (text probability per
  pixel). Sigmoid is applied internally; values > 0.3 are treated as text.

## Postprocessing (pure C++, no OpenCV)

The det model outputs a segmentation map; postprocessing converts it to text
boxes (4-point quadrilaterals):

1. Sigmoid → threshold (0.3) → binary map
2. Upsample to model input size (nearest neighbor)
3. Map back to original image coordinates
4. Find connected components (BFS flood fill, 4-connectivity)
5. For each component: compute `minAreaRect` via rotating calipers on the
   convex hull (see `sancask_geometry.h`)
6. Unclip (expand) each box by 1.6× ratio
7. Filter boxes by area (≥ 16 px) and score (≥ 0.3)
8. Return 4-point boxes (clockwise: top-left, top-right, bottom-right,
   bottom-left)

## Role in the OCR pipeline

det is the **first** step of the OCR pipeline. It detects text regions and
returns quadrilateral bounding boxes. Each box is then cropped from the
original image and sent to rec for text recognition.

rec alone cannot process multi-line full images — it only works on
single-line text crops produced by det. Therefore det is an essential
prerequisite and cannot be omitted.

The combined det + rec pipeline is exposed via the `sancask_ocr` C API
(see `core/local/OCR/PaddleOCR/include/sancask_ocr.h`), which orchestrates
det → crop → rec internally.

## Placement

| Platform | Location |
|----------|----------|
| Android | `app/src/main/assets/models/det/ch_PP-OCRv4_det_infer.onnx` |
| iOS | Bundle resources (copy to Framework) |
| macOS | Bundle resources |
| Windows | App install directory `models/det/` |
| HarmonyOS NEXT | `resources/rawfile/models/det/` |
