// SampleMacJavaTest — wrapper-driven cross-language E2E sample (plan §4.3).
//
// Mirrors `samples/sampleLinuxCppTest/main.cpp` case-for-case, but drives the
// PUBLIC Java wrapper (`wrappers/java/.../KylinOcr.java`, JDK 22 Panama) instead
// of the C ABI: C01,C02,C03,C04,C05,C06,C07,C08,C10,C11,C12,C17,C18.
// C09 (lifecycle/leak) is cpp-only (`test/e2e/cases.py` `required_for`).
//
// Rules carried over from the reference runner:
//   * rotation is NEVER implemented here — C07 calls the wrapper's `rotate180`
//     (core compute) and compares against an in-test reference;
//   * fixtures come from `--fixtures` (`int32 w`, `int32 h`, RGB HWC), never
//     from an in-repo image;
//   * the sample is the RUNNER, not the oracle: the harness compares the
//     reported values with golden.json;
//   * a failed load is a hard error (exit 2), it never degrades to a skip;
//   * `--case` filters BEFORE executing (support one id or a comma list).
//
// Exit codes: 0 all cases pass, 2 usage/load/infra, 3 at least one case failed
// (the JSON report is still written).
//
// Compile/run with JDK 22 (final Foreign Function & Memory API):
//   javac --release 22 -d <classes> KylinOcr.java SampleMacJavaTest.java
//   java -cp <classes> SampleMacJavaTest "$@"

import java.io.IOException;
import java.lang.foreign.Arena;
import java.lang.foreign.SymbolLookup;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import tech.kylinlab.kylin.ocr.KylinOcr;

public final class SampleMacJavaTest {

    private static final String SCHEMA = "kylinocr-e2e/v1";
    private static final String SAMPLE_NAME = "SampleMacJavaTest";

    private static final String DET_MODEL = "det/ch_PP-OCRv4_det_infer.onnx";
    private static final String REC_MODEL = "rec/ch_PP-OCRv4_rec_infer.onnx";
    private static final String DICT_MODEL = "rec/ppocr_keys_v1.txt";
    private static final String CLS_MODEL = "cls/ch_ppocr_mobile_v2.0_cls.onnx";
    private static final int MAX_RESULTS = 256;

    private static final String[] CASE_ORDER = {
            "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
            "C10", "C11", "C12", "C17", "C18"};

    private static final Map<String, String> CASE_NAMES = new LinkedHashMap<>();

    static {
        CASE_NAMES.put("C01", "load");
        CASE_NAMES.put("C02", "cls upright");
        CASE_NAMES.put("C03", "cls inverted");
        CASE_NAMES.put("C04", "det");
        CASE_NAMES.put("C05", "rec");
        CASE_NAMES.put("C06", "ocr");
        CASE_NAMES.put("C07", "rotate180");
        CASE_NAMES.put("C08", "error path");
        CASE_NAMES.put("C10", "concurrency");
        CASE_NAMES.put("C11", "ABI string");
        CASE_NAMES.put("C12", "max bound");
        CASE_NAMES.put("C17", "determinism");
        CASE_NAMES.put("C18", "caller-buffer ownership");
    }

    // ----------------------------------------------------------------- fixtures

    static final class Fixture {
        final int width;
        final int height;
        final byte[] rgb;

        Fixture(int width, int height, byte[] rgb) {
            this.width = width;
            this.height = height;
            this.rgb = rgb;
        }
    }

    static final class Context {
        String fixtureDir;
        String modelsDir;
        String libDir;
        int threads = 4;
        Fixture upright;
        Fixture det;
        Fixture page;
        Fixture pageCw180;
        Fixture line;
        Fixture mri;
    }

    static Fixture loadFixture(Path path) throws IOException {
        byte[] data = Files.readAllBytes(path);
        if (data.length < 8) {
            throw new IOException("malformed fixture header: " + path);
        }
        ByteBuffer header = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
        int width = header.getInt();
        int height = header.getInt();
        if (width <= 0 || height <= 0) {
            throw new IOException("malformed fixture header: " + path);
        }
        int expected = width * height * 3;
        if (data.length - 8 != expected) {
            throw new IOException("truncated fixture: " + path);
        }
        byte[] rgb = new byte[expected];
        System.arraycopy(data, 8, rgb, 0, expected);
        return new Fixture(width, height, rgb);
    }

    // -------------------------------------------------------------------- JSON

    static String jsonEscape(String raw) {
        StringBuilder out = new StringBuilder(raw.length() + 8);
        for (int i = 0; i < raw.length(); i++) {
            char ch = raw.charAt(i);
            switch (ch) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\b': out.append("\\b"); break;
                case '\f': out.append("\\f"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (ch < 0x20) {
                        out.append(String.format(Locale.ROOT, "\\u%04x", (int) ch));
                    } else {
                        out.append(ch);
                    }
            }
        }
        return out.toString();
    }

    static String jsonString(String raw) {
        return "\"" + jsonEscape(raw == null ? "" : raw) + "\"";
    }

    static String number(double value) {
        return String.format(Locale.ROOT, "%.4f", value);
    }

    // -------------------------------------------------------------------- paths

    static String joinPath(String base, String name) {
        if (base == null || base.isEmpty()) {
            return name;
        }
        char last = base.charAt(base.length() - 1);
        if (last == '/' || last == '\\') {
            return base + name;
        }
        return base + java.io.File.separator + name;
    }

    static String modelPath(Context ctx, String relative) {
        return joinPath(ctx.modelsDir, relative);
    }

    static boolean isWindows() {
        return System.getProperty("os.name", "").toLowerCase(Locale.ROOT).contains("win");
    }

    static boolean isMac() {
        return System.getProperty("os.name", "").toLowerCase(Locale.ROOT).contains("mac");
    }

    static String[] libraryCandidates(String base) {
        if (isWindows()) {
            return new String[] {base + ".dll", "lib" + base + ".dll"};
        }
        String ext = isMac() ? ".dylib" : ".so";
        return new String[] {"lib" + base + ext, base + ext};
    }

    static Path resolveLibrary(String libDir, String base) {
        String[] names = libraryCandidates(base);
        if (libDir != null && !libDir.isEmpty()) {
            for (String name : names) {
                Path candidate = Paths.get(libDir, name);
                if (Files.exists(candidate)) {
                    return candidate;
                }
            }
        }
        return Paths.get(names[0]);
    }

    static String coreLibraryName() {
        if (isWindows()) {
            return "kylin_ocr.dll";
        }
        return isMac() ? "libkylin_ocr.dylib" : "libkylin_ocr.so";
    }

    static String platformName() {
        String arch = System.getProperty("os.arch", "").toLowerCase(Locale.ROOT);
        String slug = (arch.contains("aarch64") || arch.contains("arm64")) ? "arm64" : "x64";
        if (isWindows()) {
            return "windows-" + slug;
        }
        if (isMac()) {
            return "darwin-" + slug;
        }
        return "linux-" + slug;
    }

    static String sha256File(Path path) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest(Files.readAllBytes(path));
            StringBuilder hex = new StringBuilder(bytes.length * 2);
            for (byte value : bytes) {
                hex.append(String.format(Locale.ROOT, "%02x", value & 0xFF));
            }
            return hex.toString();
        } catch (Exception error) {
            return "";
        }
    }

    // ---------------------------------------------------------------- text metrics

    static boolean isIgnorable(int cp) {
        if (cp == ' ' || cp == '\t' || cp == '\n' || cp == '\r') {
            return true;
        }
        int[] punctuation = {
                0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09,
                '(', ')', 0x00B7, 0x2022, 0x25AA, '.', '"', '\'', 0x0060,
                0x2026, 0xFF0D, '-', 0x2014};
        for (int p : punctuation) {
            if (cp == p) {
                return true;
            }
        }
        return false;
    }

    static int[] normalize(String text) {
        int[] all = text.codePoints().toArray();
        int[] kept = new int[all.length];
        int count = 0;
        for (int cp : all) {
            if (!isIgnorable(cp)) {
                kept[count++] = cp;
            }
        }
        int[] out = new int[count];
        System.arraycopy(kept, 0, out, 0, count);
        return out;
    }

    static double charSetRecall(int[] expected, int[] actual) {
        if (expected.length == 0) {
            return 1.0;
        }
        Map<Integer, Integer> expectedCounts = new LinkedHashMap<>();
        Map<Integer, Integer> actualCounts = new LinkedHashMap<>();
        for (int cp : expected) {
            expectedCounts.merge(cp, 1, Integer::sum);
        }
        for (int cp : actual) {
            actualCounts.merge(cp, 1, Integer::sum);
        }
        double matched = 0.0;
        for (Map.Entry<Integer, Integer> entry : expectedCounts.entrySet()) {
            int available = actualCounts.getOrDefault(entry.getKey(), 0);
            matched += Math.min(entry.getValue(), available);
        }
        return matched / (double) expected.length;
    }

    static int levenshteinDistance(int[] expected, int[] actual) {
        int n = expected.length;
        int m = actual.length;
        if (n == 0) {
            return m;
        }
        if (m == 0) {
            return n;
        }
        int[] previous = new int[m + 1];
        int[] current = new int[m + 1];
        for (int j = 0; j <= m; j++) {
            previous[j] = j;
        }
        for (int i = 1; i <= n; i++) {
            current[0] = i;
            for (int j = 1; j <= m; j++) {
                int substitution = previous[j - 1] + (expected[i - 1] == actual[j - 1] ? 0 : 1);
                int insertion = current[j - 1] + 1;
                int deletion = previous[j] + 1;
                current[j] = Math.min(substitution, Math.min(insertion, deletion));
            }
            int[] swap = previous;
            previous = current;
            current = swap;
        }
        return previous[m];
    }

    // ------------------------------------------------------------------ OCR runs

    static final class Aggregate {
        int blocks;
        String text = "";
        double accuracy;
        double sequential;
        double recall;
        double avgConfidence;
        boolean hasLabel;
    }

    static Aggregate runOcr(KylinOcr ocr, Context ctx, Fixture fixture, int maxResults,
                            String labelPath) {
        Aggregate aggregate = new Aggregate();
        List<KylinOcr.OcrResult> results = ocr.recognize(
                modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                modelPath(ctx, DICT_MODEL), fixture.rgb, fixture.width,
                fixture.height, maxResults);
        aggregate.blocks = results.size();
        StringBuilder text = new StringBuilder();
        double confidenceSum = 0.0;
        List<Integer> actualList = new ArrayList<>();
        for (KylinOcr.OcrResult block : results) {
            if (text.length() > 0) {
                text.append('\n');
            }
            text.append(block.text);
            confidenceSum += block.confidence;
            for (int cp : normalize(block.text)) {
                actualList.add(cp);
            }
        }
        int[] actual = new int[actualList.size()];
        for (int i = 0; i < actualList.size(); i++) {
            actual[i] = actualList.get(i);
        }
        aggregate.text = text.toString();
        aggregate.avgConfidence = results.isEmpty() ? 0.0 : confidenceSum / results.size();

        String label = null;
        if (labelPath != null && Files.isRegularFile(Paths.get(labelPath))) {
            try {
                label = Files.readString(Paths.get(labelPath), StandardCharsets.UTF_8);
            } catch (IOException ignore) {
                label = null;
            }
        }
        if (label != null) {
            aggregate.hasLabel = true;
            int[] expected = normalize(label);
            aggregate.recall = charSetRecall(expected, actual);
            int maxLen = Math.max(expected.length, actual.length);
            aggregate.sequential = maxLen > 0
                    ? 1.0 - (double) levenshteinDistance(expected, actual) / maxLen
                    : 1.0;
            aggregate.accuracy = Math.max(aggregate.sequential, aggregate.recall);
        } else {
            aggregate.accuracy = 1.0;
            aggregate.sequential = 1.0;
            aggregate.recall = 1.0;
        }
        return aggregate;
    }

    static String aggregateJson(Aggregate aggregate) {
        return "{\"blocks\":" + aggregate.blocks
                + ",\"hasLabel\":" + aggregate.hasLabel
                + ",\"accuracy\":" + number(aggregate.accuracy)
                + ",\"sequential\":" + number(aggregate.sequential)
                + ",\"recall\":" + number(aggregate.recall)
                + ",\"avgConfidence\":" + number(aggregate.avgConfidence)
                + ",\"text\":" + jsonString(aggregate.text) + "}";
    }

    // -------------------------------------------------------------------- cases

    static final class CaseResult {
        final String id;
        final String name;
        final boolean pass;
        final String detail;
        final String error;

        CaseResult(String id, String name, boolean pass, String detail, String error) {
            this.id = id;
            this.name = name;
            this.pass = pass;
            this.detail = detail;
            this.error = error;
        }
    }

    static CaseResult c01(Context ctx) {
        Map<String, List<String>> modules = new LinkedHashMap<>();
        modules.put("kylin_cls", List.of("kylin_cls_create", "kylin_cls_classify",
                "kylin_cls_destroy", "kylin_cls_last_error_message"));
        modules.put("kylin_det", List.of("kylin_det_create", "kylin_det_detect",
                "kylin_det_destroy", "kylin_det_last_error_message"));
        modules.put("kylin_rec", List.of("kylin_rec_create", "kylin_rec_recognize",
                "kylin_rec_destroy", "kylin_rec_last_error_message"));
        modules.put("kylin_ocr", List.of("kylin_ocr_create", "kylin_ocr_recognize",
                "kylin_ocr_destroy", "kylin_ocr_last_error_message",
                "kylin_image_rotate180"));

        int libraries = 0;
        int symbols = 0;
        List<String> failures = new ArrayList<>();
        try (Arena arena = Arena.ofShared()) {
            for (Map.Entry<String, List<String>> entry : modules.entrySet()) {
                Path path = resolveLibrary(ctx.libDir, entry.getKey());
                SymbolLookup lookup;
                try {
                    lookup = SymbolLookup.libraryLookup(path, arena);
                } catch (RuntimeException error) {
                    failures.add("cannot load " + path);
                    continue;
                }
                libraries++;
                for (String symbol : entry.getValue()) {
                    if (lookup.find(symbol).isPresent()) {
                        symbols++;
                    } else {
                        failures.add("missing symbol " + symbol + " in " + entry.getKey());
                    }
                }
            }
        }
        StringBuilder detail = new StringBuilder();
        detail.append("{\"libraries\":").append(libraries)
                .append(",\"symbols\":").append(symbols)
                .append(",\"failures\":[");
        for (int i = 0; i < failures.size(); i++) {
            if (i > 0) {
                detail.append(',');
            }
            detail.append(jsonString(failures.get(i)));
        }
        detail.append("]}");
        boolean pass = failures.isEmpty() && libraries == 4 && symbols == 17;
        String error = "";
        if (!pass) {
            error = !failures.isEmpty() ? failures.get(0)
                    : "only " + libraries + " libraries loaded";
        }
        return new CaseResult("C01", CASE_NAMES.get("C01"), pass, detail.toString(), error);
    }

    static CaseResult classify(KylinOcr ocr, Context ctx, Fixture fixture,
                               int expected, String id, String name) {
        int orientation = -1;
        String error = "";
        try (KylinOcr.ClsEngine cls = ocr.makeClsEngine(modelPath(ctx, CLS_MODEL))) {
            if (cls == null) {
                error = "cls unavailable: " + ocr.lastClsError();
            } else {
                orientation = cls.classify(fixture.rgb, fixture.width, fixture.height);
            }
        }
        String detail = "{\"orientation\":" + orientation
                + ",\"expected\":" + expected + "}";
        boolean pass = orientation == expected;
        if (!pass && error.isEmpty()) {
            error = "cls reported " + orientation + ", expected " + expected;
        }
        return new CaseResult(id, name, pass, detail, pass ? "" : error);
    }

    static CaseResult c04(KylinOcr ocr, Context ctx) {
        int count = -1;
        double minScore = 1.0;
        boolean inBounds = true;
        String error = "";
        try (KylinOcr.DetEngine det = ocr.makeDetEngine(modelPath(ctx, DET_MODEL))) {
            List<KylinOcr.TextBox> boxes = det.detect(
                    ctx.det.rgb, ctx.det.width, ctx.det.height, MAX_RESULTS);
            count = boxes.size();
            for (KylinOcr.TextBox box : boxes) {
                minScore = Math.min(minScore, (double) box.score);
                for (int corner = 0; corner < 4; corner++) {
                    if (box.x[corner] < 0 || box.x[corner] > ctx.det.width
                            || box.y[corner] < 0 || box.y[corner] > ctx.det.height) {
                        inBounds = false;
                    }
                }
            }
        } catch (RuntimeException failure) {
            error = "KylinDet detect failed: " + failure.getMessage();
        }
        String detail = "{\"count\":" + count + ",\"minScore\":" + number(minScore)
                + ",\"inBounds\":" + inBounds + "}";
        boolean pass = error.isEmpty() && count >= 1 && inBounds && minScore >= 0.5;
        if (!pass && error.isEmpty()) {
            error = "det: count=" + count + " minScore=" + number(minScore)
                    + " inBounds=" + inBounds;
        }
        return new CaseResult("C04", CASE_NAMES.get("C04"), pass, detail,
                pass ? "" : error);
    }

    static CaseResult c05(KylinOcr ocr, Context ctx) {
        String text = "";
        double confidence = 0.0;
        String error = "";
        try (KylinOcr.RecEngine rec = ocr.makeRecEngine(
                modelPath(ctx, REC_MODEL), modelPath(ctx, DICT_MODEL))) {
            KylinOcr.RecResult result = rec.recognize(
                    ctx.line.rgb, ctx.line.width, ctx.line.height, 1024);
            text = result.text;
            confidence = result.confidence;
        } catch (RuntimeException failure) {
            error = "KylinRec recognize failed: " + failure.getMessage();
        }
        String detail = "{\"text\":" + jsonString(text)
                + ",\"confidence\":" + number(confidence)
                + ",\"textLength\":" + text.getBytes(StandardCharsets.UTF_8).length + "}";
        boolean pass = error.isEmpty() && !text.isEmpty() && confidence >= 0.5;
        if (!pass && error.isEmpty()) {
            error = "rec: empty text or low confidence " + number(confidence);
        }
        return new CaseResult("C05", CASE_NAMES.get("C05"), pass, detail,
                pass ? "" : error);
    }

    static CaseResult c06(KylinOcr ocr, Context ctx) {
        String[] names = {"det", "page", "mri"};
        Fixture[] fixtures = {ctx.det, ctx.page, ctx.mri};
        StringBuilder detail = new StringBuilder("{\"fixtures\":[");
        boolean ok = true;
        String firstError = "";
        for (int i = 0; i < names.length; i++) {
            Aggregate aggregate = runOcr(ocr, ctx, fixtures[i], MAX_RESULTS,
                    joinPath(ctx.fixtureDir, names[i] + ".txt"));
            if (i > 0) {
                detail.append(',');
            }
            detail.append("{\"name\":").append(jsonString(names[i]))
                    .append(",\"result\":").append(aggregateJson(aggregate)).append('}');
            if (aggregate.blocks < 1 || aggregate.blocks > MAX_RESULTS
                    || aggregate.recall < 0.85 || aggregate.sequential < 0.85) {
                ok = false;
                if (firstError.isEmpty()) {
                    firstError = names[i] + ": blocks=" + aggregate.blocks
                            + " recall=" + number(aggregate.recall)
                            + " sequential=" + number(aggregate.sequential);
                }
            }
        }
        detail.append("]}");
        return new CaseResult("C06", CASE_NAMES.get("C06"), ok, detail.toString(),
                ok ? "" : firstError);
    }

    static byte[] referenceRotate180(byte[] src, int width, int height) {
        byte[] out = new byte[src.length];
        for (int y = 0; y < height; y++) {
            int srcRow = y * width * 3;
            int dstRow = (height - 1 - y) * width * 3;
            for (int x = 0; x < width; x++) {
                int from = srcRow + x * 3;
                int to = dstRow + (width - 1 - x) * 3;
                out[to] = src[from];
                out[to + 1] = src[from + 1];
                out[to + 2] = src[from + 2];
            }
        }
        return out;
    }

    static CaseResult c07(KylinOcr ocr, Context ctx) {
        Fixture src = ctx.upright;
        int bytes = src.rgb.length;
        byte[] rotated = ocr.rotate180(src.rgb, src.width, src.height);
        byte[] expected = referenceRotate180(src.rgb, src.width, src.height);
        boolean matches = java.util.Arrays.equals(rotated, expected);
        byte[] doubleRotated = ocr.rotate180(rotated, src.width, src.height);
        boolean roundTrip = java.util.Arrays.equals(doubleRotated, src.rgb);
        String detail = "{\"bytes\":" + bytes + ",\"matchesReference\":" + matches
                + ",\"roundTrip\":" + roundTrip + "}";
        boolean pass = matches && roundTrip;
        return new CaseResult("C07", CASE_NAMES.get("C07"), pass, detail,
                pass ? "" : "rotation does not match the reference transform");
    }

    static CaseResult c08(KylinOcr ocr, Context ctx) {
        String badDet = modelPath(ctx, "does/not/exist_det.onnx");
        String badRec = modelPath(ctx, "does/not/exist_rec.onnx");
        String badDict = modelPath(ctx, "does/not/exist_dict.txt");

        boolean ocrRefused = false;
        String ocrError = "";
        try {
            List<KylinOcr.OcrResult> ignored = ocr.recognize(
                    badDet, badRec, badDict, ctx.line.rgb, ctx.line.width,
                    ctx.line.height, 1);
            // Returning blocks for a non-existent model would be a silent fallback.
            ocrRefused = ignored.isEmpty();
            ocrError = ocr.lastError();
        } catch (RuntimeException failure) {
            ocrRefused = true;
            ocrError = ocr.lastError();
            if (ocrError == null || ocrError.isEmpty()) {
                ocrError = failure.getMessage();
            }
        }
        ocrRefused = ocrRefused && ocrError != null && !ocrError.isEmpty();

        boolean detRefused = false;
        try (KylinOcr.DetEngine det = ocr.makeDetEngine(badDet)) {
            // An engine means the invalid path was accepted: not refused.
            detRefused = false;
        } catch (RuntimeException failure) {
            detRefused = true;
        }
        String detError = ocr.lastDetError();
        detRefused = detRefused && detError != null && !detError.isEmpty();

        String detail = "{\"ocrRefused\":" + ocrRefused
                + ",\"detRefused\":" + detRefused
                + ",\"ocrError\":" + jsonString(ocrError) + "}";
        boolean pass = ocrRefused && detRefused;
        return new CaseResult("C08", CASE_NAMES.get("C08"), pass, detail,
                pass ? "" : "invalid model paths did not fail with a message");
    }

    static final class Outcome {
        boolean ok = true;
        int mismatches = 0;
        String error = "";
    }

    static Aggregate singleThreadReference(KylinOcr ocr, Context ctx) {
        return runOcr(ocr, ctx, ctx.page, MAX_RESULTS,
                joinPath(ctx.fixtureDir, "page.txt"));
    }

    static CaseResult c10(Context ctx) {
        Aggregate reference;
        try (KylinOcr referenceOcr = new KylinOcr(ctx.libDir)) {
            reference = singleThreadReference(referenceOcr, ctx);
        } catch (RuntimeException failure) {
            return new CaseResult("C10", CASE_NAMES.get("C10"), false,
                    "{\"threads\":" + ctx.threads + ",\"iterationsPerThread\":10"
                            + ",\"referenceBlocks\":0,\"mismatches\":0}",
                    "reference engine creation failed: " + failure.getMessage());
        }

        List<Outcome> outcomes = new ArrayList<>();
        ExecutorService pool = Executors.newFixedThreadPool(ctx.threads);
        List<Future<Outcome>> futures = new ArrayList<>();
        for (int t = 0; t < ctx.threads; t++) {
            futures.add(pool.submit(() -> {
                Outcome outcome = new Outcome();
                try (KylinOcr workerOcr = new KylinOcr(ctx.libDir)) {
                    for (int i = 0; i < 10; i++) {
                        Aggregate sample = singleThreadReference(workerOcr, ctx);
                        if (sample.blocks != reference.blocks
                                || !sample.text.equals(reference.text)
                                || Math.abs(sample.accuracy - reference.accuracy) > 1e-3) {
                            outcome.mismatches++;
                            if (outcome.error.isEmpty()) {
                                outcome.error = "thread result differs from the "
                                        + "single-thread reference";
                            }
                        }
                    }
                } catch (RuntimeException failure) {
                    outcome.ok = false;
                    outcome.error = "thread engine creation failed: "
                            + failure.getMessage();
                }
                return outcome;
            }));
        }
        for (Future<Outcome> future : futures) {
            try {
                outcomes.add(future.get());
            } catch (Exception failure) {
                Outcome failed = new Outcome();
                failed.ok = false;
                failed.error = "worker failed: " + failure.getMessage();
                outcomes.add(failed);
            }
        }
        pool.shutdown();
        try {
            pool.awaitTermination(10, TimeUnit.MINUTES);
        } catch (InterruptedException ignore) {
            Thread.currentThread().interrupt();
        }

        boolean ok = reference.blocks > 0;
        int mismatches = 0;
        String firstError = "";
        for (Outcome outcome : outcomes) {
            if (!outcome.ok) {
                ok = false;
                if (firstError.isEmpty()) {
                    firstError = outcome.error;
                }
            }
            mismatches += outcome.mismatches;
        }
        if (mismatches > 0) {
            ok = false;
            if (firstError.isEmpty()) {
                firstError = "concurrent results diverged";
            }
        }
        String detail = "{\"threads\":" + ctx.threads + ",\"iterationsPerThread\":10"
                + ",\"referenceBlocks\":" + reference.blocks
                + ",\"mismatches\":" + mismatches + "}";
        return new CaseResult("C10", CASE_NAMES.get("C10"), ok, detail,
                ok ? "" : firstError);
    }

    static CaseResult c11(KylinOcr ocr, Context ctx) {
        boolean truncationHeld = true;
        String truncatedText = "";
        String recError = "";
        try (KylinOcr.RecEngine rec = ocr.makeRecEngine(
                modelPath(ctx, REC_MODEL), modelPath(ctx, DICT_MODEL))) {
            KylinOcr.RecResult full = rec.recognize(
                    ctx.line.rgb, ctx.line.width, ctx.line.height, 1024);
            // A 16-byte caller window: the core may write at most 15 bytes plus
            // the terminator. The wrapper allocates exactly that window, so the
            // bytes past `out_text_size` are not observable from Java; the
            // length and prefix checks are the observable half of the contract.
            KylinOcr.RecResult small = rec.recognize(
                    ctx.line.rgb, ctx.line.width, ctx.line.height, 16);
            truncatedText = small.text;
            int truncatedBytes = truncatedText.getBytes(StandardCharsets.UTF_8).length;
            if (truncatedBytes < 1 || truncatedBytes > 15) {
                truncationHeld = false;
            }
            if (!full.text.startsWith(truncatedText)) {
                truncationHeld = false;
            }
        } catch (RuntimeException failure) {
            truncationHeld = false;
            recError = ocr.lastRecError();
        }

        List<KylinOcr.OcrResult> blocks = ocr.recognize(
                modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                modelPath(ctx, DICT_MODEL), ctx.page.rgb, ctx.page.width,
                ctx.page.height, 64);
        int maxTextLen = 0;
        int multibyteBlocks = 0;
        boolean ok = true;
        String firstError = "";
        for (int i = 0; i < blocks.size(); i++) {
            String text = blocks.get(i).text;
            int byteLength = text.getBytes(StandardCharsets.UTF_8).length;
            maxTextLen = Math.max(maxTextLen, byteLength);
            if (byteLength > 1023) {
                ok = false;
                if (firstError.isEmpty()) {
                    firstError = "text beyond the documented 1023-byte cap";
                }
            }
            boolean multibyte = false;
            for (int j = 0; j < text.length(); j++) {
                if (text.charAt(j) > 0x7F) {
                    multibyte = true;
                    break;
                }
            }
            if (multibyte) {
                multibyteBlocks++;
            }
        }
        if (!truncationHeld) {
            ok = false;
            if (firstError.isEmpty()) {
                firstError = recError.isEmpty() ? "truncation contract violated"
                        : "truncation contract violated: " + recError;
            }
        }
        String detail = "{\"blocks\":" + blocks.size()
                + ",\"maxTextLen\":" + maxTextLen
                + ",\"multibyteBlocks\":" + multibyteBlocks
                + ",\"truncatedBytes\":"
                + truncatedText.getBytes(StandardCharsets.UTF_8).length
                + ",\"truncationHeld\":" + truncationHeld + "}";
        boolean pass = ok && multibyteBlocks > 0;
        if (!pass && firstError.isEmpty()) {
            firstError = "no multi-byte (CJK) text observed";
        }
        return new CaseResult("C11", CASE_NAMES.get("C11"), pass, detail,
                pass ? "" : firstError);
    }

    static CaseResult c12(KylinOcr ocr, Context ctx) {
        int detCount = -1;
        String error = "";
        try (KylinOcr.DetEngine det = ocr.makeDetEngine(modelPath(ctx, DET_MODEL))) {
            detCount = det.detect(ctx.det.rgb, ctx.det.width, ctx.det.height, 1).size();
        } catch (RuntimeException failure) {
            error = "det with max_boxes=1 failed: " + failure.getMessage();
        }
        List<KylinOcr.OcrResult> blocks;
        try {
            blocks = ocr.recognize(
                    modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                    modelPath(ctx, DICT_MODEL), ctx.det.rgb, ctx.det.width,
                    ctx.det.height, 1);
        } catch (RuntimeException failure) {
            return new CaseResult("C12", CASE_NAMES.get("C12"), false,
                    "{\"detMax\":1,\"detCount\":" + detCount
                            + ",\"ocrMax\":1,\"ocrCount\":-1,\"firstText\":\"\"}",
                    "recognize with max_results=1 failed: " + failure.getMessage());
        }
        String firstText = blocks.isEmpty() ? "" : blocks.get(0).text;
        String detail = "{\"detMax\":1,\"detCount\":" + detCount
                + ",\"ocrMax\":1,\"ocrCount\":" + blocks.size()
                + ",\"firstText\":" + jsonString(firstText) + "}";
        // A bound that is "not exceeded" because nothing came back is not evidence:
        // the page fixture has more blocks than 1, so both calls must return exactly
        // one filled result (cpp asserts the same).
        boolean pass = error.isEmpty() && detCount == 1 && blocks.size() == 1
                && !firstText.isEmpty();
        if (!pass && error.isEmpty()) {
            error = "a max_* bound was not exercised (expected exactly 1 result)";
        }
        return new CaseResult("C12", CASE_NAMES.get("C12"), pass, detail,
                pass ? "" : error);
    }

    static CaseResult c17(KylinOcr ocr, Context ctx) {
        List<KylinOcr.OcrResult> reference = ocr.recognize(
                modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                modelPath(ctx, DICT_MODEL), ctx.page.rgb, ctx.page.width,
                ctx.page.height, MAX_RESULTS);
        if (reference.isEmpty()) {
            return new CaseResult("C17", CASE_NAMES.get("C17"), false,
                    "{\"repeats\":5,\"blocks\":0,\"mismatches\":0,\"text\":\"\"}",
                    "reference recognize produced no blocks");
        }
        List<String> referenceText = new ArrayList<>();
        List<Float> referenceConfidence = new ArrayList<>();
        for (KylinOcr.OcrResult block : reference) {
            referenceText.add(block.text);
            referenceConfidence.add(block.confidence);
        }
        String joined = String.join("\n", referenceText);
        int repeats = 5;
        int mismatches = 0;
        for (int i = 0; i < repeats; i++) {
            List<KylinOcr.OcrResult> sample = ocr.recognize(
                    modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                    modelPath(ctx, DICT_MODEL), ctx.page.rgb, ctx.page.width,
                    ctx.page.height, MAX_RESULTS);
            if (sample.size() != reference.size()) {
                mismatches++;
                continue;
            }
            for (int b = 0; b < sample.size(); b++) {
                if (!sample.get(b).text.equals(referenceText.get(b))
                        || Math.abs(sample.get(b).confidence
                        - referenceConfidence.get(b)) > 1e-3) {
                    mismatches++;
                    break;
                }
            }
        }
        String detail = "{\"repeats\":" + repeats + ",\"blocks\":" + reference.size()
                + ",\"mismatches\":" + mismatches
                + ",\"text\":" + jsonString(joined) + "}";
        boolean pass = mismatches == 0 && !reference.isEmpty();
        return new CaseResult("C17", CASE_NAMES.get("C17"), pass, detail,
                pass ? "" : "repeated runs diverged across blocks");
    }

    static CaseResult c18(KylinOcr ocr, Context ctx) {
        List<KylinOcr.OcrResult> blocks = ocr.recognize(
                modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                modelPath(ctx, DICT_MODEL), ctx.page.rgb, ctx.page.width,
                ctx.page.height, 3);
        // The cap is only meaningful if the image has more blocks than the cap:
        // without this control, "count <= 3" would pass on an empty result.
        List<KylinOcr.OcrResult> full = ocr.recognize(
                modelPath(ctx, DET_MODEL), modelPath(ctx, REC_MODEL),
                modelPath(ctx, DICT_MODEL), ctx.page.rgb, ctx.page.width,
                ctx.page.height, 256);
        int count = blocks.size();
        int fullCount = full.size();
        boolean filled = count > 0;
        for (KylinOcr.OcrResult block : blocks) {
            if (block.text.isEmpty()) {
                filled = false;
            }
        }
        // The wrapper allocates its own result array, so slots past `out_count`
        // are not observable from Java. The observable part of the contract is
        // that the caller's cap TRUNCATES: 3 is honoured while 256 returns more.
        boolean capEnforced = fullCount > count && count > 0 && count <= 3;
        String detail = "{\"count\":" + count + ",\"fullCount\":" + fullCount
                + ",\"capEnforced\":" + capEnforced + "}";
        boolean pass = filled && capEnforced;
        return new CaseResult("C18", CASE_NAMES.get("C18"), pass, detail,
                pass ? "" : "max_results=3 did not truncate a larger result set");
    }

    // -------------------------------------------------------------------- main

    static void usage() {
        System.err.println("usage: SampleMacJavaTest --fixtures DIR --models DIR "
                + "--lib-dir DIR --out FILE [--threads N] [--case ID]");
    }

    static boolean caseSelected(String selection, String id) {
        if (selection == null || selection.isEmpty()) {
            return true;
        }
        for (String token : selection.split(",")) {
            if (token.trim().equals(id)) {
                return true;
            }
        }
        return false;
    }

    static String writeReport(Context ctx, List<CaseResult> cases, String outPath)
            throws IOException {
        int passed = 0;
        for (CaseResult result : cases) {
            if (result.pass) {
                passed++;
            }
        }
        int failed = cases.size() - passed;

        StringBuilder json = new StringBuilder();
        json.append("{\n  \"schema\": ").append(jsonString(SCHEMA)).append(",\n")
                .append("  \"lang\": \"java\",\n")
                .append("  \"sample\": ").append(jsonString(SAMPLE_NAME)).append(",\n")
                .append("  \"artifact\": {\"core\": ")
                .append(jsonString(coreLibraryName()))
                .append(", \"sha256\": ")
                .append(jsonString(sha256File(resolveLibrary(ctx.libDir, "kylin_ocr"))))
                .append("},\n")
                .append("  \"platform\": ").append(jsonString(platformName())).append(",\n")
                .append("  \"cases\": [\n");
        for (int i = 0; i < cases.size(); i++) {
            if (i > 0) {
                json.append(",\n");
            }
            CaseResult result = cases.get(i);
            json.append("    {\"id\": ").append(jsonString(result.id))
                    .append(", \"name\": ").append(jsonString(result.name))
                    .append(", \"status\": ").append(jsonString(result.pass ? "pass" : "fail"))
                    .append(", \"detail\": ").append(result.detail)
                    .append(", \"error\": ").append(jsonString(result.error))
                    .append('}');
        }
        json.append("\n  ],\n  \"summary\": {\"total\": ").append(cases.size())
                .append(", \"passed\": ").append(passed)
                .append(", \"failed\": ").append(failed)
                .append(", \"skipped\": 0},\n")
                .append("  \"fixtures\": ").append(jsonString(ctx.fixtureDir)).append(",\n")
                .append("  \"models\": ").append(jsonString(ctx.modelsDir)).append("\n}\n");

        Path path = Paths.get(outPath);
        Path parent = path.getParent();
        if (parent != null) {
            Files.createDirectories(parent);
        }
        Files.writeString(path, json.toString(), StandardCharsets.UTF_8);
        return passed + "/" + cases.size();
    }

    public static void main(String[] args) {
        Context ctx = new Context();
        String outPath = null;
        String onlyCase = "";

        int index = 0;
        while (index < args.length) {
            String arg = args[index++];
            switch (arg) {
                case "--fixtures":
                    if (index >= args.length) {
                        System.err.println("missing value for --fixtures");
                        usage();
                        System.exit(2);
                    }
                    ctx.fixtureDir = args[index++];
                    break;
                case "--models":
                    if (index >= args.length) {
                        System.err.println("missing value for --models");
                        usage();
                        System.exit(2);
                    }
                    ctx.modelsDir = args[index++];
                    break;
                case "--lib-dir":
                    if (index >= args.length) {
                        System.err.println("missing value for --lib-dir");
                        usage();
                        System.exit(2);
                    }
                    ctx.libDir = args[index++];
                    break;
                case "--out":
                    if (index >= args.length) {
                        System.err.println("missing value for --out");
                        usage();
                        System.exit(2);
                    }
                    outPath = args[index++];
                    break;
                case "--threads":
                    if (index >= args.length) {
                        System.err.println("missing value for --threads");
                        usage();
                        System.exit(2);
                    }
                    try {
                        ctx.threads = Integer.parseInt(args[index++]);
                    } catch (NumberFormatException error) {
                        System.err.println("invalid --threads value");
                        usage();
                        System.exit(2);
                    }
                    break;
                case "--case":
                    if (index >= args.length) {
                        System.err.println("missing value for --case");
                        usage();
                        System.exit(2);
                    }
                    onlyCase = args[index++];
                    break;
                case "--help":
                case "-h":
                    usage();
                    return;
                default:
                    System.err.println("unknown argument: " + arg);
                    usage();
                    System.exit(2);
            }
        }
        if (outPath == null || isEmpty(ctx.fixtureDir) || isEmpty(ctx.modelsDir)
                || isEmpty(ctx.libDir)) {
            usage();
            System.exit(2);
        }
        if (ctx.threads < 1) {
            ctx.threads = 1;
        }

        try {
            ctx.upright = loadFixture(Paths.get(joinPath(ctx.fixtureDir, "upright.rgb")));
            ctx.det = loadFixture(Paths.get(joinPath(ctx.fixtureDir, "det.rgb")));
            ctx.page = loadFixture(Paths.get(joinPath(ctx.fixtureDir, "page.rgb")));
            ctx.line = loadFixture(Paths.get(joinPath(ctx.fixtureDir, "line.rgb")));
            ctx.mri = loadFixture(Paths.get(joinPath(ctx.fixtureDir, "mri.rgb")));
            ctx.pageCw180 = loadFixture(
                    Paths.get(joinPath(ctx.fixtureDir, "page_cw180.rgb")));
        } catch (IOException error) {
            System.err.println(SAMPLE_NAME + ": " + error.getMessage());
            System.exit(2);
        }

        KylinOcr ocr;
        try {
            ocr = new KylinOcr(ctx.libDir);
        } catch (RuntimeException error) {
            System.err.println(SAMPLE_NAME + ": cannot load the native core: "
                    + error.getMessage());
            System.exit(2);
            return;
        }

        List<CaseResult> cases = new ArrayList<>();
        try {
            // Selection happens BEFORE the producer runs: `--case C11` must not
            // execute the other cases.
            Set<String> selected = new LinkedHashSet<>();
            for (String id : CASE_ORDER) {
                if (caseSelected(onlyCase, id)) {
                    selected.add(id);
                }
            }
            if (selected.contains("C01")) {
                cases.add(c01(ctx));
            }
            if (selected.contains("C02")) {
                cases.add(classify(ocr, ctx, ctx.page, 0, "C02", CASE_NAMES.get("C02")));
            }
            if (selected.contains("C03")) {
                cases.add(classify(ocr, ctx, ctx.pageCw180, 1, "C03",
                        CASE_NAMES.get("C03")));
            }
            if (selected.contains("C04")) {
                cases.add(c04(ocr, ctx));
            }
            if (selected.contains("C05")) {
                cases.add(c05(ocr, ctx));
            }
            if (selected.contains("C06")) {
                cases.add(c06(ocr, ctx));
            }
            if (selected.contains("C07")) {
                cases.add(c07(ocr, ctx));
            }
            if (selected.contains("C08")) {
                cases.add(c08(ocr, ctx));
            }
            if (selected.contains("C10")) {
                cases.add(c10(ctx));
            }
            if (selected.contains("C11")) {
                cases.add(c11(ocr, ctx));
            }
            if (selected.contains("C12")) {
                cases.add(c12(ocr, ctx));
            }
            if (selected.contains("C17")) {
                cases.add(c17(ocr, ctx));
            }
            if (selected.contains("C18")) {
                cases.add(c18(ocr, ctx));
            }

            for (CaseResult result : cases) {
                System.err.println("[" + result.id + "] " + result.name + " "
                        + (result.pass ? "pass" : "FAIL"));
                if (!result.pass && !result.error.isEmpty()) {
                    System.err.println("      " + result.error);
                }
            }

            int passed = 0;
            for (CaseResult result : cases) {
                if (result.pass) {
                    passed++;
                }
            }
            String summary = writeReport(ctx, cases, outPath);
            System.err.println("wrote " + outPath + " (" + summary + " cases pass)");
            System.exit(cases.size() - passed == 0 ? 0 : 3);
        } catch (IOException error) {
            System.err.println(SAMPLE_NAME + ": cannot write " + outPath + ": "
                    + error.getMessage());
            System.exit(2);
        } finally {
            ocr.close();
        }
    }

    static boolean isEmpty(String value) {
        return value == null || value.isEmpty();
    }
}
