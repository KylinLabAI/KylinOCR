package tech.kylinlab.kylin.ocr;

import java.lang.foreign.Arena;
import java.lang.foreign.FunctionDescriptor;
import java.lang.foreign.Linker;
import java.lang.foreign.MemoryLayout;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.SymbolLookup;
import java.lang.foreign.ValueLayout;
import java.lang.invoke.MethodHandle;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Thin JVM binding over {@code libkylin_ocr} / {@code libkylin_cls} /
 * {@code libkylin_det} / {@code libkylin_rec} (C ABI).
 *
 * <p>It performs NO OCR computation — it only loads the prebuilt native library,
 * marshals Java types to/from C, and surfaces the core's {@code kylin_*} API.
 * This matches the other KylinOCR thin wrappers (Dart FFI, Swift dlopen FFI).
 *
 * <p>Requires a JDK with the Foreign Function & Memory API (Java 22+, Panama).
 *
 * <p>Layout of the C {@code KylinOcrResult} (derived from kylin_ocr.h):
 * <pre>
 *   box[8]    : offset 0    (32 bytes)
 *   text_len  : offset 32   (4 bytes, authoritative UTF-8 length)
 *   text[1024]: offset 36   (1024 bytes, UTF-8)
 *   confidence: offset 1060 (4 bytes)   → structSize = 1064
 * </pre>
 */
public final class KylinOcr implements AutoCloseable {

    /** C {@code KylinOcrResult}: float box[8]; int text_len; char text[1024]; float confidence. */
    static final MemoryLayout OCR_RESULT_LAYOUT = MemoryLayout.structLayout(
            MemoryLayout.sequenceLayout(8, ValueLayout.JAVA_FLOAT).withName("box"),
            ValueLayout.JAVA_INT.withName("text_len"),
            MemoryLayout.sequenceLayout(1024, ValueLayout.JAVA_BYTE).withName("text"),
            ValueLayout.JAVA_FLOAT.withName("confidence"));

    /** C {@code KylinTextBox}: float x[4]; float y[4]; float score. */
    static final MemoryLayout TEXT_BOX_LAYOUT = MemoryLayout.structLayout(
            MemoryLayout.sequenceLayout(4, ValueLayout.JAVA_FLOAT).withName("x"),
            MemoryLayout.sequenceLayout(4, ValueLayout.JAVA_FLOAT).withName("y"),
            ValueLayout.JAVA_FLOAT.withName("score"));

    private static final long OCR_RESULT_SIZE = OCR_RESULT_LAYOUT.byteSize();
    private static final long BOX_OFFSET = OCR_RESULT_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("box"));
    private static final long TEXT_LEN_OFFSET = OCR_RESULT_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("text_len"));
    private static final long TEXT_OFFSET = OCR_RESULT_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("text"));
    private static final long TEXT_CAPACITY = OCR_RESULT_LAYOUT
            .select(MemoryLayout.PathElement.groupElement("text")).byteSize();
    private static final long CONFIDENCE_OFFSET = OCR_RESULT_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("confidence"));

    private static final long TEXT_BOX_SIZE = TEXT_BOX_LAYOUT.byteSize();
    private static final long TEXT_BOX_X_OFFSET = TEXT_BOX_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("x"));
    private static final long TEXT_BOX_Y_OFFSET = TEXT_BOX_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("y"));
    private static final long TEXT_BOX_SCORE_OFFSET = TEXT_BOX_LAYOUT.byteOffset(
            MemoryLayout.PathElement.groupElement("score"));

    static {
        // ABI drift must fail loudly: 8*4 + 4 + 1024 + 4 = 1064; 4*4 + 4*4 + 4 = 36.
        if (OCR_RESULT_SIZE != 1064 || TEXT_BOX_SIZE != 36) {
            throw new IllegalStateException(
                    "KylinOCR C ABI layout drift: KylinOcrResult=" + OCR_RESULT_SIZE
                            + " bytes, KylinTextBox=" + TEXT_BOX_SIZE + " bytes");
        }
    }

    private final Arena arena;
    private final SymbolLookup ocrLib;
    private final SymbolLookup clsLib; // nullable
    private final SymbolLookup detLib;
    private final SymbolLookup recLib;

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
    private final MethodHandle hClsLastError;

    // Downcall handles for the det module.
    private final MethodHandle hDetCreate;
    private final MethodHandle hDetDetect;
    private final MethodHandle hDetDestroy;
    private final MethodHandle hDetLastError;

    // Downcall handles for the rec module.
    private final MethodHandle hRecCreate;
    private final MethodHandle hRecRecognize;
    private final MethodHandle hRecDestroy;
    private final MethodHandle hRecLastError;

    /** Opens the native libraries from {@code libDir} (or package/app-owned paths). */
    public KylinOcr(String libDir) {
        String resolved = (libDir == null || libDir.isEmpty()) ? defaultLibDir() : libDir;
        preloadDeclaredRuntime(resolved);
        this.arena = Arena.ofShared();
        this.ocrLib = SymbolLookup.libraryLookup(findLib("kylin_ocr", resolved), arena);
        SymbolLookup cls = null;
        try {
            cls = SymbolLookup.libraryLookup(findLib("kylin_cls", resolved), arena);
        } catch (RuntimeException ignore) {
            // Rotation disabled — graceful, like the other wrappers.
        }
        this.clsLib = cls;
        // det/rec are required modules: a missing library must fail loudly.
        this.detLib = SymbolLookup.libraryLookup(findLib("kylin_det", resolved), arena);
        this.recLib = SymbolLookup.libraryLookup(findLib("kylin_rec", resolved), arena);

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
            hClsLastError = downcall(clsLib, "kylin_cls_last_error_message",
                    FunctionDescriptor.of(ValueLayout.ADDRESS));
        } else {
            hClsCreate = hClsClassify = hClsDestroy = hClsLastError = null;
        }

        hDetCreate = downcall(detLib, "kylin_det_create",
                FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.ADDRESS));
        hDetDetect = downcall(detLib, "kylin_det_detect",
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
        hDetDestroy = downcall(detLib, "kylin_det_destroy",
                FunctionDescriptor.ofVoid(ValueLayout.ADDRESS));
        hDetLastError = downcall(detLib, "kylin_det_last_error_message",
                FunctionDescriptor.of(ValueLayout.ADDRESS));

        hRecCreate = downcall(recLib, "kylin_rec_create",
                FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.ADDRESS,
                        ValueLayout.ADDRESS));
        hRecRecognize = downcall(recLib, "kylin_rec_recognize",
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT,
                        ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
        hRecDestroy = downcall(recLib, "kylin_rec_destroy",
                FunctionDescriptor.ofVoid(ValueLayout.ADDRESS));
        hRecLastError = downcall(recLib, "kylin_rec_last_error_message",
                FunctionDescriptor.of(ValueLayout.ADDRESS));
    }

    private MethodHandle downcall(String name, FunctionDescriptor f) {
        return downcall(ocrLib, name, f);
    }

    private MethodHandle downcall(SymbolLookup lib, String name, FunctionDescriptor f) {
        MemorySegment sym = lib.find(name)
                .orElseThrow(() -> new IllegalStateException("missing symbol: " + name));
        return linker.downcallHandle(sym, f);
    }

    private static final String OS_NAME =
            System.getProperty("os.name", "").toLowerCase();

    /** Bind the declared ONNX Runtime before the core's import resolves it.
     *
     * The core links ONNX Runtime as a load-time dependency, so the OS loader picks
     * the first module named {@code onnxruntime.dll} it finds — which on Windows is
     * often NOT the build the core was compiled against: Windows 11 ships one in
     * System32 (Windows ML). Loading the staged file from the resolved app-owned
     * bundle by absolute path registers it under the same module name first, so
     * every later import binds to it. {@code -Dkylin.ocr.runtime.lib=...} remains
     * an optional diagnostic override; no environment variable is consulted.
     */
    private static void preloadDeclaredRuntime(String libDir) {
        String override = System.getProperty("kylin.ocr.runtime.lib", "").trim();
        if (!override.isEmpty()) {
            System.load(java.nio.file.Path.of(override).toAbsolutePath().toString());
            return;
        }
        if (libDir == null || libDir.isEmpty()) {
            return;
        }
        for (String name : runtimeFileNames()) {
            java.nio.file.Path candidate = java.nio.file.Path.of(libDir, name);
            if (java.nio.file.Files.isRegularFile(candidate)) {
                System.load(candidate.toAbsolutePath().toString());
                return;
            }
        }
    }

    /** Platform spellings of the ONNX Runtime module declared in the contract. */
    private static String[] runtimeFileNames() {
        if (OS_NAME.contains("win")) {
            return new String[] { "onnxruntime.dll" };
        }
        return new String[] { OS_NAME.contains("mac")
                ? "libonnxruntime.dylib" : "libonnxruntime.so" };
    }

    /** Platform spellings for a logical library name, e.g. {@code kylin_ocr}. */
    private static String[] libFileNames(String base) {
        if (OS_NAME.contains("win")) {
            // Windows artifacts have no `lib` prefix: kylin_ocr.dll.
            return new String[] { base + ".dll", "lib" + base + ".dll" };
        }
        String ext = OS_NAME.contains("mac") ? ".dylib" : ".so";
        return new String[] { "lib" + base + ext, base + ext };
    }

    private static String storeSlug() {
        String os = OS_NAME.contains("win") ? "windows"
                : OS_NAME.contains("mac") ? "darwin" : "linux";
        String archName = System.getProperty("os.arch", "").toLowerCase();
        String arch = archName.contains("aarch64") || archName.contains("arm64") ? "arm64" : "x64";
        return os + "-" + arch;
    }

    /** Package-relative and in-repo stage candidates; never an environment variable. */
    private static String defaultLibDir() {
        try {
            java.nio.file.Path source = java.nio.file.Path.of(
                    KylinOcr.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            java.nio.file.Path base = java.nio.file.Files.isDirectory(source) ? source : source.getParent();
            if (base == null) return "";
            String slug = storeSlug();
            java.nio.file.Path packaged = base.resolveSibling("lib").resolve(slug);
            if (java.nio.file.Files.isDirectory(packaged)) return packaged.toString();
            for (java.nio.file.Path cursor = base; cursor != null; cursor = cursor.getParent()) {
                java.nio.file.Path staged = cursor.resolve("build").resolve(slug)
                        .resolve("release").resolve("stage").resolve("lib");
                if (java.nio.file.Files.isDirectory(staged)) return staged.toString();
            }
        } catch (Exception ignore) {
            // Fall through to the platform loader.
        }
        return "";
    }

    private static java.nio.file.Path findLib(String base, String dir) {
        String[] names = libFileNames(base);
        if (dir != null) {
            for (String name : names) {
                java.nio.file.Path p = java.nio.file.Path.of(dir, name);
                if (java.nio.file.Files.exists(p)) return p;
            }
        }
        // Not staged locally: hand the loader the platform filename so it can
        // use its standard search path.
        return java.nio.file.Path.of(names[0]);
    }

    /** Invoke a downcall handle, unwrapping checked exceptions.
     *
     * `MethodHandle.invoke` is signature-polymorphic: `h.invoke(args)` binds the
     * `Object[]` as ONE argument, so a downcall expecting `(MemorySegment)MemorySegment`
     * receives an `Object[]` and the JVM throws `ClassCastException` before any
     * native code runs. `invokeWithArguments` spreads the array across the handle's
     * parameters, which is what the varargs helper has always meant. It also covers
     * the zero-argument case (`readError`), where `invoke(emptyArray)` failed the same way.
     */
    @SuppressWarnings("unchecked")
    private <T> T call(MethodHandle h, Object... args) {
        try {
            return (T) h.invokeWithArguments(args);
        } catch (Throwable t) {
            throw new RuntimeException("native call failed: " + h, t);
        }
    }

    private String readError(MethodHandle h) {
        if (h == null) return null;
        MemorySegment s = call(h);
        if (s == null || s.equals(MemorySegment.NULL)) return null;
        return s.reinterpret(Long.MAX_VALUE).getString(0L, StandardCharsets.UTF_8);
    }

    /** Last error message from the native ocr module (thread-local). */
    public String lastError() {
        return readError(hLastError);
    }

    /** Last error message from the native cls module (thread-local). */
    public String lastClsError() {
        return readError(hClsLastError);
    }

    /** Last error message from the native det module (thread-local). */
    public String lastDetError() {
        return readError(hDetLastError);
    }

    /** Last error message from the native rec module (thread-local). */
    public String lastRecError() {
        return readError(hRecLastError);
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

    /** A single detected text box — mirror of the C {@code KylinTextBox}. */
    public static final class TextBox {
        public final float[] x;   // 4 corner x coordinates
        public final float[] y;   // 4 corner y coordinates
        public final float score;
        TextBox(float[] x, float[] y, float score) {
            this.x = x;
            this.y = y;
            this.score = score;
        }
    }

    /** A single recognition result — text + average confidence. */
    public static final class RecResult {
        public final String text;
        public final float confidence;
        RecResult(String text, float confidence) {
            this.text = text;
            this.confidence = confidence;
        }
    }

    /** A live det (text detection) engine handle. */
    public final class DetEngine implements AutoCloseable {
        private final MemorySegment handle;

        DetEngine(MemorySegment handle) { this.handle = handle; }

        /** Detect text boxes in an RGB HWC uint8 buffer. */
        public List<TextBox> detect(byte[] rgb, int width, int height, int maxBoxes) {
            MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
            MemorySegment outBuf = arena.allocate(TEXT_BOX_SIZE * maxBoxes);
            MemorySegment countSeg = arena.allocate(ValueLayout.JAVA_INT);
            int ret = call(hDetDetect, handle, src, width, height,
                    outBuf, maxBoxes, countSeg);
            if (ret != 0) {
                throw new IllegalStateException("kylin_det_detect failed: "
                        + lastDetError());
            }
            int count = countSeg.get(ValueLayout.JAVA_INT, 0L);
            List<TextBox> out = new ArrayList<>(count);
            for (int i = 0; i < count; i++) {
                long base = i * TEXT_BOX_SIZE;
                float[] x = new float[4];
                float[] y = new float[4];
                for (int j = 0; j < 4; j++) {
                    x[j] = outBuf.get(ValueLayout.JAVA_FLOAT,
                            base + TEXT_BOX_X_OFFSET + j * 4L);
                    y[j] = outBuf.get(ValueLayout.JAVA_FLOAT,
                            base + TEXT_BOX_Y_OFFSET + j * 4L);
                }
                float score = outBuf.get(ValueLayout.JAVA_FLOAT,
                        base + TEXT_BOX_SCORE_OFFSET);
                out.add(new TextBox(x, y, score));
            }
            return out;
        }

        @Override
        public void close() {
            call(hDetDestroy, handle);
        }
    }

    /** A live rec (text recognition) engine handle. */
    public final class RecEngine implements AutoCloseable {
        private final MemorySegment handle;

        RecEngine(MemorySegment handle) { this.handle = handle; }

        /** Recognize one line of text in an RGB HWC uint8 buffer. */
        public RecResult recognize(byte[] rgb, int width, int height, int outTextSize) {
            MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
            MemorySegment outText = arena.allocate(outTextSize);
            MemorySegment confidence = arena.allocate(ValueLayout.JAVA_FLOAT);
            int ret = call(hRecRecognize, handle, src, width, height,
                    outText, outTextSize, confidence);
            if (ret != 0) {
                throw new IllegalStateException("kylin_rec_recognize failed: "
                        + lastRecError());
            }
            // rec has no text_len: the buffer is NUL-terminated UTF-8.
            int len = 0;
            while (len < outTextSize
                    && outText.get(ValueLayout.JAVA_BYTE, (long) len) != 0) {
                len++;
            }
            byte[] bytes = new byte[len];
            MemorySegment.copy(outText, ValueLayout.JAVA_BYTE, 0L, bytes, 0, len);
            return new RecResult(new String(bytes, StandardCharsets.UTF_8),
                    confidence.get(ValueLayout.JAVA_FLOAT, 0L));
        }

        @Override
        public void close() {
            call(hRecDestroy, handle);
        }
    }

    /**
     * Build a det engine from a model path. det is a required module: a
     * construction failure throws {@link IllegalStateException} carrying
     * {@link #lastDetError()} (never returns null).
     */
    public DetEngine makeDetEngine(String modelPath) {
        MemorySegment cstr = arena.allocateFrom(modelPath);
        MemorySegment h = call(hDetCreate, cstr);
        if (h == null || h.equals(MemorySegment.NULL)) {
            throw new IllegalStateException("det engine unavailable: " + lastDetError());
        }
        return new DetEngine(h);
    }

    /**
     * Build a rec engine from a model + dictionary path. rec is a required
     * module: a construction failure throws {@link IllegalStateException}
     * carrying {@link #lastRecError()} (never returns null).
     */
    public RecEngine makeRecEngine(String modelPath, String dictPath) {
        MemorySegment model = arena.allocateFrom(modelPath);
        MemorySegment dict = arena.allocateFrom(dictPath);
        MemorySegment h = call(hRecCreate, model, dict);
        if (h == null || h.equals(MemorySegment.NULL)) {
            throw new IllegalStateException("rec engine unavailable: " + lastRecError());
        }
        return new RecEngine(h);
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
        if (handle == null || handle.equals(MemorySegment.NULL)) {
            // Never a silent empty list: an OCR failure must be distinguishable
            // from "the image contained no text" (plan C08/C12).
            throw new IllegalStateException("kylin_ocr_create failed: " + lastError());
        }
        try {
            MemorySegment src = arena.allocateFrom(ValueLayout.JAVA_BYTE, rgb);
            MemorySegment outBuf = arena.allocate(OCR_RESULT_SIZE * maxResults);
            MemorySegment countSeg = arena.allocate(ValueLayout.JAVA_INT);
            int ret = call(hRecognize, handle, src, width, height,
                    outBuf, maxResults, countSeg);
            if (ret != 0) {
                throw new IllegalStateException("kylin_ocr_recognize failed: "
                        + lastError());
            }
            int count = countSeg.get(ValueLayout.JAVA_INT, 0L);
            List<OcrResult> out = new ArrayList<>(count);
            for (int i = 0; i < count; i++) {
                long base = i * OCR_RESULT_SIZE;
                float[] box = new float[8];
                for (int b = 0; b < 8; b++) {
                    box[b] = outBuf.get(ValueLayout.JAVA_FLOAT,
                            base + BOX_OFFSET + b * 4L);
                }
                int textLen = outBuf.get(ValueLayout.JAVA_INT,
                        base + TEXT_LEN_OFFSET);
                String text;
                // Defensive clamp: trust the contract (text_len <= 1023) but never
                // read past the text buffer into the neighbouring struct.
                int len = textLen > 0 ? Math.min(textLen, (int) TEXT_CAPACITY) : 0;
                if (len > 0) {
                    byte[] bytes = new byte[len];
                    for (int t = 0; t < len; t++) {
                        bytes[t] = outBuf.get(ValueLayout.JAVA_BYTE,
                                base + TEXT_OFFSET + t);
                    }
                    text = new String(bytes, StandardCharsets.UTF_8);
                } else {
                    text = "";
                }
                float conf = outBuf.get(ValueLayout.JAVA_FLOAT,
                        base + CONFIDENCE_OFFSET);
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
