# API — C ABI reference

KylinOCR exposes a stable, `extern "C"` ABI from four shared libraries
(`libkylin_cls`, `libkylin_det`, `libkylin_rec`, `libkylin_ocr`). All functions
below are the **real exported symbols** from the headers under
`core/local/`; signatures are copied verbatim. Headers are also staged into
`dist/packages/include/kylin/{cls,det,rec,ocr}` by `scripts/package.sh`.

Memory model notes that apply to all modules:

- Every `*_create()` returns an opaque engine handle, or `NULL` on failure
  (e.g. missing ONNX model / directory).
- Every `*_destroy()` accepts `NULL` and is a safe no-op.
- Input pixels are always **RGB, HWC layout, uint8** (`width`, `height` in px).
- Caller-allocated output buffers must be pre-sized (`max_results` /
  `max_boxes` / `out_text_size`); the actual count/size is written back.

Wrappers (`wrappers/dart` → `package:kylin_ocr`, plus java / swift / objc)
expose **equivalent APIs** over this ABI via FFI / JNI / P/Invoke / NAPI, so
the same create/operate/destroy lifecycle is visible in each language.

---

## libkylin_cls — direction classification

Header: `core/local/RotationDetect/PaddleDetect/cls/include/kylin_cls.h`

```c
KylinCls* kylin_cls_create(const char* model_path);
int kylin_cls_classify(KylinCls* handle, const uint8_t* rgb_data,
                       int width, int height);
void kylin_cls_destroy(KylinCls* handle);
```

- `kylin_cls_create` — Create a cls engine. `model_path` is the ONNX cls model
  (e.g. `ch_ppocr_mobile_v2.0_cls.onnx`). Returns handle or `NULL`.
- `kylin_cls_classify` — Classify text direction. Returns `0` = upright (0°),
  `1` = upside-down (180°), `-1` = error.
- `kylin_cls_destroy` — Free the engine; `NULL` is a no-op.

Opaque type: `typedef struct KylinCls KylinCls;`

---

## libkylin_det — text detection (DB)

Header: `core/local/OCR/PaddleOCR/det/include/kylin_det.h`

```c
typedef struct {
    float x[4];   // x coordinates of 4 corners
    float y[4];   // y coordinates of 4 corners
    float score;  // detection confidence (0.0–1.0)
} KylinTextBox;

KylinDet* kylin_det_create(const char* model_path);
int kylin_det_detect(KylinDet* handle, const uint8_t* rgb_data,
                     int width, int height,
                     KylinTextBox* out_boxes, int max_boxes, int* out_count);
void kylin_det_destroy(KylinDet* handle);
```

- `kylin_det_create` — Create a det engine. `model_path` is the ONNX det model
  (e.g. `ch_PP-OCRv4_det_infer.onnx`). Returns handle or `NULL`.
- `kylin_det_detect` — Detect text regions. Writes up to `max_boxes` boxes into
  the caller-allocated `out_boxes`, storing the actual count in `*out_count`.
  Returns `0` on success, `-1` on error.
- `kylin_det_destroy` — Free the engine; `NULL` is a no-op.

Corners are ordered clockwise: top-left, top-right, bottom-right, bottom-left.
Opaque type: `typedef struct KylinDet KylinDet;`

---

## libkylin_rec — text recognition

Header: `core/local/OCR/PaddleOCR/rec/include/kylin_rec.h`

```c
KylinRec* kylin_rec_create(const char* model_path, const char* dict_path);
int kylin_rec_recognize(KylinRec* handle, const uint8_t* rgb_data,
                        int width, int height,
                        char* out_text, int out_text_size,
                        float* out_confidence);
void kylin_rec_destroy(KylinRec* handle);
```

- `kylin_rec_create` — Create a rec engine. `model_path` is the ONNX rec model
  (`ch_PP-OCRv4_rec_infer.onnx`); `dict_path` is the dictionary file (one
  character per line, UTF-8, e.g. `ppocr_keys_v1.txt`). Returns handle or `NULL`.
- `kylin_rec_recognize` — Recognize text in a single-line image region. Writes
  null-terminated UTF-8 text into `out_text` (buffer size `out_text_size`);
  `out_confidence` receives average confidence (0.0–1.0) and may be `NULL`.
  Returns `0` on success, `-1` on error.
- `kylin_rec_destroy` — Free the engine; `NULL` is a no-op.

rec processes single-line text crops only (not full multi-line images) — pair it
with det. Opaque type: `typedef struct KylinRec KylinRec;`

---

## libkylin_ocr — combined det + rec pipeline

Header: `core/local/OCR/PaddleOCR/include/kylin_ocr.h`

```c
typedef struct {
    float box[8];       // 4 points: x0,y0,x1,y1,x2,y2,x3,y3
    char  text[1024];   // recognized text (UTF-8, null-terminated)
    float confidence;   // recognition confidence (0.0–1.0)
} KylinOcrResult;

KylinOcr* kylin_ocr_create(const char* det_model_path,
                           const char* rec_model_path,
                           const char* dict_path);
int kylin_ocr_recognize(KylinOcr* handle, const uint8_t* rgb_data,
                        int width, int height,
                        KylinOcrResult* out_results, int max_results,
                        int* out_count);
void kylin_ocr_destroy(KylinOcr* handle);
```

- `kylin_ocr_create` — Create a combined engine (det + rec). Takes the det model,
  rec model and dictionary paths. Returns handle or `NULL`.
- `kylin_ocr_recognize` — Run the full det → crop → rec pipeline. Results
  (text + 4-point box + confidence) are written to the caller-allocated
  `out_results` (up to `max_results`); actual count goes to `*out_count`.
  Returns `0` on success, `-1` on error.
- `kylin_ocr_destroy` — Free the engine; `NULL` is a no-op.

`box[8]` is 4 corner points `(x0,y0,x1,y1,x2,y2,x3,y3)` ordered clockwise from
top-left. `libkylin_ocr` already links det + rec and is self-contained. Note:
cls (rotation) should be applied **before** this pipeline when orientation may
be flipped. Opaque type: `typedef struct KylinOcr KylinOcr;`

---

## Deprecated / legacy names

The pre-migration symbols `sancask_*` are gone. All public entry points now use
the `kylin_*` prefix.