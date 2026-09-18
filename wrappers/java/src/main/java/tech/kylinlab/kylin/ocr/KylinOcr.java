package tech.kylinlab.kylin.ocr;

import java.lang.foreign.Arena;
import java.lang.foreign.FunctionDescriptor;
import java.lang.foreign.Linker;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.SymbolLookup;
import java.lang.foreign.ValueLayout;
import java.lang.invoke.MethodHandle;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Thin JVM binding over {@code libkylin_ocr} / {@code libkylin_cls} (C ABI).
 *
 * <p>It performs NO OCR computation — it only loads the prebuilt native library,
 * marshals Java types to/from C, and surfaces the core's {@code kylin_*} API.
 * This matches the other KylinOCR thin wrappers (Dart FFI, Swift dlopen FFI).
 *
 * <p>Requires a JDK with the Foreign Function & Memory API (Java 22+, Panama).
 *
 * <p>Layout of the C {@code KylinOcrResult} (keep in sync with kylin_ocr.h):
 * <pre>
 *   box[8]    : offset 0    (32 bytes)
 *   text_len  : offset 32   (4 bytes, authoritative UTF-8 length)
 *   text[1024]: offset 36   (1024 bytes, UTF-8)
 *   confidence: offset 1060 (4 bytes)   → structSize = 1064
 * </pre>
 */
public final class KylinOcr implements AutoCloseable {

    private static final long STRUCT_SIZE = 1064;

    private final Arena arena;
    private final SymbolLookup ocrLib;
    private final SymbolLookup clsLib; // nullable

    private final Linker linker = Linker.nativeLinker();

    // Downcall handles for the ocr module.
    private final MethodHandle hCreate;
    private final MethodHandle hRecognize;
    private final MethodHandle hDestroy;
    private final MethodHandle hLastError;
    private final MethodHandle hRotate180;

    // Downcall handles for the cls module (may be null).
    private final MethodHandle hClsCreate;
    private final MethodHandle hClsClassify;
    private final MethodHandle hClsDestroy;

    /** Opens the native libraries from {@code libDir} (or the loader search path). */
    public KylinOcr(String libDir) {
        this.arena = Arena.ofShared();
        this.ocrLib = SymbolLookup.libraryLookup(findLib("libkylin_ocr", libDir), arena);
        SymbolLookup cls = null;
        try {
            cls = SymbolLookup.libraryLookup(findLib("libkylin_cls", libDir), arena);
        } catch (RuntimeException ignore) {
            // Rotation disabled — graceful, like the other wrappers.
        }
        this.clsLib = cls;

        hCreate = downcall("kylin_ocr_create",
                FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.ADDRESS,
                        ValueLayout.ADDRESS, ValueLayout.ADDRESS));
        hRecognize = downcall("kylin_ocr_recognize",
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
        hDestroy = downcall("kylin_ocr_destroy",
                FunctionDescriptor.ofVoid(ValueLayout.ADDRESS));
        hLastError = downcall("kylin_ocr_last_error_message",
                FunctionDescriptor.of(ValueLayout.ADDRESS));
        hRotate180 = downcall("kylin_image_rotate180",
                FunctionDescriptor.ofVoid(ValueLayout.ADDRESS, ValueLayout.JAVA_INT,
                        ValueLayout.JAVA_INT, ValueLayout.ADDRESS));

        if (clsLib != null) {
            hClsCreate = downcall(clsLib, "kylin_cls_create",
                    FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            hClsClassify = downcall(clsLib, "kylin_cls_classify",
                    FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS,
                            ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT));
            hClsDestroy = downcall(clsLib, "kylin_cls_destroy",
                    FunctionDescriptor.ofVoid(ValueLayout.ADDRESS));
        } else {
            hClsCreate = hClsClassify = hClsDestroy = null;
        }
    }

    private MethodHandle downcall(String name, FunctionDescriptor f) {
        return downcall(ocrLib, name, f);
    }

    private MethodHandle downcall(SymbolLookup lib, String name, FunctionDescriptor f) {
        MemorySegment sym = lib.find(name)
                .orElseThrow(() -> new IllegalStateException("missing symbol: " + name));
        return linker.downcallHandle(sym, f);
    }

    private static java.nio.file.Path findLib(String name, String dir) {
        if (dir != null) {
            java.nio.file.Path p = java.nio.file.Path.of(dir, name);
            if (java.nio.file.Files.exists(p)) return p;
        }
        return java.nio.file.Path.of(name);
    }

    /** Invoke a downcall handle, unwrapping checked exceptions. */
    @SuppressWarnings("unchecked")
    private <T> T call(MethodHandle h, Object... args) {
        try {
            return (T) h.invoke(args);
        } catch (Throwable t) {
            throw new RuntimeException("native call failed: " + h, t);
        }
    }

    /** Last error message from the native ocr module (thread-local). */
    public String lastError() {
        MemorySegment s = call(hLastError);
        if (s == null || s.equals(MemorySegment.NULL)) return null;
        return s.reinterpret(Long.MAX_VALUE).getString(0L, StandardCharsets.UTF_8);
    }

    /** A live cls (rotation) engine handle. */
    public final class ClsEngine implements AutoCloseable {
        private final MemorySegment handle;

        ClsEngine(MemorySegment handle) { this.handle = handle; }

        /** 0 = upright, 1 = upside-down, -1 = error. */
        public int classify(byte[] rgb, int width, int height) {
            if (hClsClassify == null) return -1;
            MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
            return call(hClsClassify, handle, src, width, height);
        }

        @Override
        public void close() {
            if (hClsDestroy != null) call(hClsDestroy, handle);
        }
    }

    /** Build a cls engine from a model path, or null if cls is unavailable. */
    public ClsEngine makeClsEngine(String modelPath) {
        if (hClsCreate == null) return null;
        MemorySegment cstr = arena.allocateFrom(modelPath);
        MemorySegment h = call(hClsCreate, cstr);
        if (h == null || h.equals(MemorySegment.NULL)) return null;
        return new ClsEngine(h);
    }

    /** Rotate an RGB HWC image 180° using the native core (all compute in core). */
    public byte[] rotate180(byte[] rgb, int width, int height) {
        MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
        MemorySegment dst = arena.allocate(rgb.length);
        call(hRotate180, src, width, height, dst);
        byte[] out = new byte[rgb.length];
        MemorySegment.copy(dst, ValueLayout.JAVA_BYTE, 0L, out, 0, rgb.length);
        return out;
    }

    /** A single OCR result — mirror of the C {@code KylinOcrResult}. */
    public static final class OcrResult {
        public final float[] box;        // 8 floats
        public final String text;        // UTF-8
        public final float confidence;   // 0.0 – 1.0
        OcrResult(float[] box, String text, float confidence) {
            this.box = box;
            this.text = text;
            this.confidence = confidence;
        }
    }

    /** Recognize text in an RGB HWC uint8 buffer (rgb.length == width*height*3). */
    public List<OcrResult> recognize(String detModel, String recModel, String dictPath,
                                     byte[] rgb, int width, int height, int maxResults) {
        MemorySegment det = arena.allocateFrom(detModel);
        MemorySegment rec = arena.allocateFrom(recModel);
        MemorySegment dict = arena.allocateFrom(dictPath);
        MemorySegment handle = call(hCreate, det, rec, dict);
        if (handle == null || handle.equals(MemorySegment.NULL)) return List.of();
        try {
            MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
            MemorySegment outBuf = arena.allocate(STRUCT_SIZE * maxResults);
            MemorySegment countSeg = arena.allocate(ValueLayout.JAVA_INT);
            int ret = call(hRecognize, handle, src, width, height,
                    outBuf, maxResults, countSeg);
            if (ret != 0) return List.of();
            int count = countSeg.get(ValueLayout.JAVA_INT, 0L);
            List<OcrResult> out = new ArrayList<>(count);
            for (int i = 0; i < count; i++) {
                long base = i * STRUCT_SIZE;
                float[] box = new float[8];
                for (int b = 0; b < 8; b++) {
                    box[b] = outBuf.get(ValueLayout.JAVA_FLOAT, base + b * 4L);
                }
                int textLen = outBuf.get(ValueLayout.JAVA_INT, base + 32L);
                String text;
                // Defensive clamp: trust the contract (text_len <= 1023) but never
                // read past the 1024-byte text buffer into the neighbouring struct.
                int len = textLen > 0 ? Math.min(textLen, 1024) : 0;
                if (len > 0) {
                    byte[] bytes = new byte[len];
                    for (int t = 0; t < len; t++) {
                        bytes[t] = outBuf.get(ValueLayout.JAVA_BYTE, base + 36L + t);
                    }
                    text = new String(bytes, StandardCharsets.UTF_8);
                } else {
                    text = "";
                }
                float conf = outBuf.get(ValueLayout.JAVA_FLOAT, base + 1060L);
                out.add(new OcrResult(box, text, conf));
            }
            return out;
        } finally {
            call(hDestroy, handle);
        }
    }

    /** Convenience overload using the default max result count. */
    public List<OcrResult> recognize(String detModel, String recModel, String dictPath,
                                     byte[] rgb, int width, int height) {
        return recognize(detModel, recModel, dictPath, rgb, width, height, 256);
    }

    @Override
    public void close() {
        arena.close();
    }
}
