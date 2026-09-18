# KylinOCR — Java (JVM) thin binding

A **thin** JVM binding over the KylinOCR C ABI core (`libkylin_ocr` /
`libkylin_cls`). It performs **no OCR computation** — it only loads the prebuilt
native library, marshals Java types to/from C, and surfaces the core's
`kylin_*` API. This mirrors the other KylinOCR thin wrappers (Dart FFI, Swift
dlopen FFI).

## Build

Uses the [Foreign Function & Memory API (Panama)](https://openjdk.org/projects/panama/)
— standard in **JDK 22+**. No JNI bridge to compile; the binding links the
native library at runtime via `SymbolLookup.libraryLookup(...)`.

```bash
mvn package   # produces kylin-ocr-1.0.0.jar
```

## Consumption

The native core binary is pulled from KylinArtifacts by the consumer and passed
in as `libDir`:

```java
try (KylinOcr ocr = new KylinOcr("/path/to/staged/lib")) {
    byte[] rgb = Files.readAllBytes(Path.of("page.png")); // RGB HWC uint8
    List<KylinOcr.OcrResult> blocks =
        ocr.recognize("det.onnx", "rec.onnx", "ppocr_keys_v1.txt", rgb, w, h);
    try (KylinOcr.ClsEngine cls = ocr.makeClsEngine("cls.onnx")) {
        int dir = (cls != null) ? cls.classify(rgb, w, h) : -1; // 0 upright / 1 flipped
    }
}
```

## Note for Kotlin

Kotlin/JVM can consume this artifact directly (`tech.kylinlab:kylin-ocr`);
the `kotlin` language binding in the SSoT matrix is satisfied by this JVM
module (Kotlin calls the same `KylinOcr` class).
