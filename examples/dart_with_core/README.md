# examples/dart_with_core

Integration demo for the **zero-wrapper C ABI path from Dart**: load
`libkylin_cls` directly with `dart:ffi` and drive the same
create / operate / destroy lifecycle as `examples/core_only_cpp/main.cpp` —
no `package:kylin_ocr` facade involved.

See `examples/dart_with_wrapper` for the high-level `OcrEngine` facade instead.

## Prerequisites

1. Build and stage the core libraries (this writes
   `build/<platform>/release/stage/lib/`):

   ```bash
   python3 scripts/build.py build --platform darwin-x64 --lang cpp     # adjust the slug
   ```

2. A cls ONNX model. The default is the SDK-bundled
   `core/local/models/cls/ch_ppocr_mobile_v2.0_cls.onnx`; pass a different
   path as the second argument to override.

## Run

```bash
cd examples/dart_with_core
dart pub get
dart run bin/dart_with_core.dart <path-to-raw-rgb> [<cls-model.onnx>]
```

The demo reads a tiny raw RGB (HWC) file whose first 8 bytes are the width and
height as little-endian int32, followed by `width * height * 3` RGB bytes —
the same trivial format as `core_only_cpp` so it has no image-library
dependency. It then calls `kylin_cls_create` / `kylin_cls_classify` /
`kylin_cls_destroy` and prints the text-direction label
(`0` = upright, `1` = upside-down / 180°).

Path resolution: the image argument is resolved relative to the current working
directory (like any CLI file argument); a **relative** model path is resolved
relative to the repo root (use an absolute path to point at a model elsewhere).

Exit codes: `0` success, `1` runtime error, `2` usage error.

### Generate a tiny raw RGB file

```bash
python3 - <<'PY'
import struct, sys
w, h = 32, 32
rgb = bytes((x * 7) & 0xFF for x in range(w * h * 3))
with open(sys.argv[1] if len(sys.argv) > 1 else "demo.rgb", "wb") as f:
    f.write(struct.pack("<ii", w, h) + rgb)
PY
```

### Runtime library lookup

On macOS the shared libs are not in the default dyld search path. If
`DynamicLibrary.open` cannot find the ONNX Runtime dependency, point dyld at
the staged libs (and ONNX Runtime if it lives outside `/usr/local/lib`):

```bash
DYLD_LIBRARY_PATH="$PWD/../../build/darwin-x64/release/stage/lib:/usr/local/lib" \
  dart run bin/dart_with_core.dart <path-to-raw-rgb>
```

## API

Signatures for every exported symbol are documented in
[docs/api.md](../../docs/api.md).
