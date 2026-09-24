# examples/core_only_cpp

Integration demo for the **zero-wrapper path**: link directly against the
Kylin C ABI (`libkylin_ocr`, `libkylin_cls`) with no wrapper framework.

## Prerequisites

- `core/local` built and staged by `scripts/build.py` into
  `build/<platform>/release/stage/`:

  ```bash
  python3 scripts/build.py build --platform darwin-x64 --lang cpp     # adjust the slug
  ```

- A cls ONNX model (e.g. `core/local/models/cls/ch_ppocr_mobile_v2.0_cls.onnx`).

## Build

```bash
cd examples/core_only_cpp
g++ main.cpp -o cls_demo \
  -I../../build/darwin-x64/release/stage/include/kylin/cls \
  -I../../build/darwin-x64/release/stage/include/kylin/ocr \
  -L../../build/darwin-x64/release/stage/lib -lkylin_ocr -lkylin_cls
```

Add `-Wl,-rpath,$PWD/../../build/darwin-x64/release/stage/lib` if the shared libs
are not in the dynamic linker search path at runtime.

## Run

```bash
./cls_demo <path-to-image> [<cls-model.onnx>]
```

The demo reads a tiny raw RGB (HWC) file whose first bytes are the width and
height as plain ints, then calls `kylin_cls_create` / `kylin_cls_classify` /
`kylin_cls_destroy`. It exits `0` on success, `1` on a runtime error, and `2`
on a usage error. Replace `loadRawRgb` with your real image decoder and swap in
`<kylin_det.h>` / `<kylin_rec.h>` / `<kylin_ocr.h>` to exercise the other
modules.

## API

Signatures for every exported symbol are documented in
[docs/api.md](../../docs/api.md).