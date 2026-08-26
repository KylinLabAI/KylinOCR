#nullable enable
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Threading.Tasks;
using Windows.Foundation;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;
using Windows.Storage.Streams;

namespace SanCask.OcrCore
{
    /// <summary>
    /// SanCaskOcrCore — platform-native OCR implementation for Windows.
    ///
    /// Engine selection (automatic, runtime):
    ///   1. Microsoft.Windows.Vision.TextRecognizer (Windows Copilot Runtime) —
    ///      NPU-accelerated; faster and more accurate than the legacy OcrEngine,
    ///      and exposes per-word confidence. Only available on Copilot+ PCs with
    ///      an NPU and Windows App SDK 1.6+. The WinRT type is loaded via
    ///      reflection so this file compiles whether or not the host project
    ///      references the Microsoft.Windows.Vision / Microsoft.Graphics.Imaging
    ///      NuGet packages. If the type isn't registered or the device has no
    ///      NPU, IsAvailable() returns false and we silently fall through.
    ///   2. Windows.Media.Ocr (legacy WinRT OCR) — fallback. Built-in on
    ///      Windows 10+ (1809+ for Chinese), no NPU required, no per-word
    ///      confidence (reported as 1.0).
    ///
    /// Both engines emit the same output: a list of maps with
    ///   "text"       (string)
    ///   "bbox"       (int[4] = [x1, y1, x2, y2] in pixel coordinates)
    ///   "confidence" (double in [0.0, 1.0])
    ///
    /// This module has NO Flutter dependency — it only uses WinRT / Windows
    /// App SDK APIs. The Dart wrapper's Flutter plugin calls this class via a
    /// thin binding layer (or a future C# SDK wrapper calls it directly).
    ///
    /// Rotation detection (PaddleOCR cls):
    ///   Before OCR, a PaddleOCR cls direction classifier (sancask_cls C API,
    ///   backed by ch_ppocr_mobile_v2.0_cls.onnx) runs on the image to detect
    ///   0° (upright) vs 180° (upside-down) text orientation. If 180° is
    ///   detected, the bitmap is re-decoded with a 180° rotation transform
    ///   before being handed to the OCR engine. The cls model is loaded
    ///   lazily from models/cls/ under the app directory. If the model is
    ///   missing or the cls call fails, rotation detection is silently
    ///   skipped (graceful degradation — OCR proceeds on the original image).
    ///   The native handle is released on Dispose()/Destroy().
    /// </summary>
    public class SanCaskOcrCore : IDisposable
    {
        // ----------------------------------------------------------------
        // Vision (Microsoft.Windows.Vision) — reflection handles.
        // Resolved once on first use; null when the WinRT projection is not
        // registered (no Windows App SDK / NuGet packages referenced by the
        // host project, or running on a Windows version that predates the API).
        // ----------------------------------------------------------------
        private static readonly Type? TextRecognizerType = FindWinrtType(
            "Microsoft.Windows.Vision", "TextRecognizer", "Microsoft.Windows.Vision");
        private static readonly Type? TextRecognizerOptionsType = FindWinrtType(
            "Microsoft.Windows.Vision", "TextRecognizerOptions", "Microsoft.Windows.Vision");
        private static readonly Type? ImageBufferType = FindWinrtType(
            "Microsoft.Graphics.Imaging", "ImageBuffer", "Microsoft.Graphics.Imaging");
        // ImageBuffer has two factory methods across Windows App SDK versions:
        //   CreateBufferAttachedToBitmap (newer, used in current WinForms sample)
        //   CreateForSoftwareBitmap      (older, used in initial docs samples)
        // Resolve whichever is present so Vision works on either build.
        private static readonly MethodInfo? CreateImageBufferMethod =
            ImageBufferType?.GetMethod("CreateBufferAttachedToBitmap", BindingFlags.Static | BindingFlags.Public)
            ?? ImageBufferType?.GetMethod("CreateForSoftwareBitmap", BindingFlags.Static | BindingFlags.Public);

        // Cached TextRecognizer instance. CreateAsync() loads the NPU model, so
        // reuse across calls. Lazily set; null until first successful creation.
        private object? _visionRecognizer;
        // Set when model load fails once — skip Vision on subsequent calls so
        // we don't pay the failed-create cost on every image.
        private bool _visionDisabled;

        // ----------------------------------------------------------------
        // PaddleOCR cls (direction classification) — P/Invoke + cached handle.
        // The cls model (ch_ppocr_mobile_v2.0_cls.onnx) classifies whether the
        // text in the image is upright (0°) or upside-down (180°). The native
        // handle is created on first use and destroyed on Dispose().
        // ----------------------------------------------------------------
        private const string CLS_LIB = "sancask_cls";

        [DllImport(CLS_LIB, CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Ansi)]
        private static extern IntPtr sancask_cls_create(string modelPath);

        [DllImport(CLS_LIB, CallingConvention = CallingConvention.Cdecl)]
        private static extern int sancask_cls_classify(IntPtr handle, byte[] rgbData, int width, int height);

        [DllImport(CLS_LIB, CallingConvention = CallingConvention.Cdecl)]
        private static extern void sancask_cls_destroy(IntPtr handle);

        // Cached cls engine handle. Created lazily on first DetectRotation call.
        // Once it has been attempted (success or failure), _clsAttempted is set
        // so we don't repeatedly hit the filesystem on every OCR call.
        private IntPtr clsHandle = IntPtr.Zero;
        private bool _clsAttempted;

        /// <summary>
        /// Recognize text in an image file.
        /// </summary>
        /// <param name="imagePath">Absolute filesystem path to the image.</param>
        /// <returns>List of result maps. Each map has:
        ///   - "text":       string
        ///   - "bbox":       int[] = [x1, y1, x2, y2] in pixel coords
        ///   - "confidence": double (0.0–1.0; legacy OcrEngine reports 1.0)
        /// </returns>
        public async Task<List<Dictionary<string, object>>> RecognizeAsync(string imagePath)
        {
            var file = await StorageFile.GetFileFromPathAsync(imagePath);
            using var stream = await file.OpenAsync(FileAccessMode.Read);

            var decoder = await BitmapDecoder.CreateAsync(stream);
            var bitmap = await decoder.GetSoftwareBitmapAsync();

            // PaddleOCR cls direction classification — runs BEFORE OCR. If the
            // image is detected as 180° upside-down, re-decode the same stream
            // with a 180° rotation transform so the OCR engine sees upright text.
            // Failures here are swallowed: if cls is unavailable or errors, we
            // proceed with the original (un-rotated) bitmap.
            try
            {
                int rotation = await DetectRotation(imagePath);
                if (rotation == 1)
                {
                    stream.Seek(0);
                    var rotDecoder = await BitmapDecoder.CreateAsync(stream);
                    rotDecoder.BitmapTransform.Rotation = BitmapRotation.Clockwise180Degrees;
                    bitmap = await rotDecoder.GetSoftwareBitmapAsync();
                }
            }
            catch
            {
                // Rotation detection failed — fall through with original bitmap.
            }

            // Prefer NPU-accelerated Microsoft.Windows.Vision when available;
            // fall through to legacy OcrEngine on any failure. We do NOT call
            // MakeAvailableAsync() here — that triggers a system download flow
            // with a consent prompt, which is outside the SDK's remit. If the
            // user wants Vision, they can pre-install it; otherwise we fall back.
            if (IsVisionAvailable() && !_visionDisabled)
            {
                try
                {
                    var recognizer = await GetOrCreateVisionRecognizerAsync();
                    return RecognizeWithVision(recognizer, bitmap);
                }
                catch
                {
                    // Vision failed for this call — fall back to OcrEngine.
                    // We don't permanently disable Vision here because the
                    // failure may be image-specific (e.g., corrupt bitmap).
                }
            }

            return await RecognizeWithOcrEngineAsync(bitmap);
        }

        /// <summary>
        /// Check whether any OCR engine is available on this device.
        /// Returns true if either Microsoft.Windows.Vision (NPU) or the legacy
        /// Windows.Media.Ocr language packs are usable.
        /// </summary>
        public bool IsAvailable()
        {
            return IsVisionAvailable() || IsOcrEngineAvailable();
        }

        // ================================================================
        // Engine 1: Microsoft.Windows.Vision (NPU-accelerated, preferred)
        // ================================================================

        private static bool IsVisionAvailable()
        {
            if (TextRecognizerType == null
                || ImageBufferType == null
                || CreateImageBufferMethod == null)
            {
                return false;  // WinRT types not registered — package not installed.
            }
            try
            {
                // TextRecognizer.IsAvailable() is a static method that returns
                // false when the device has no NPU or the model isn't installed.
                var isAvailable = TextRecognizerType
                    .GetMethod("IsAvailable", BindingFlags.Static | BindingFlags.Public)?
                    .Invoke(null, null);
                return isAvailable is true;
            }
            catch
            {
                return false;
            }
        }

        private async Task<object> GetOrCreateVisionRecognizerAsync()
        {
            if (_visionRecognizer != null) return _visionRecognizer;

            var createAsyncMethod = TextRecognizerType!
                .GetMethod("CreateAsync", BindingFlags.Static | BindingFlags.Public)
                ?? throw new InvalidOperationException(
                    "TextRecognizer.CreateAsync not found on projected type");

            var asyncOp = createAsyncMethod.Invoke(null, null)
                ?? throw new InvalidOperationException(
                    "TextRecognizer.CreateAsync returned null");

            try
            {
                _visionRecognizer = await AwaitIAsyncOperation(asyncOp);
                return _visionRecognizer;
            }
            catch
            {
                // Model load failed (e.g., NPU driver issue, model corrupted).
                // Don't retry on subsequent calls — fail fast and use OcrEngine.
                _visionDisabled = true;
                throw;
            }
        }

        private List<Dictionary<string, object>> RecognizeWithVision(
            object recognizer, SoftwareBitmap bitmap)
        {
            // Wrap SoftwareBitmap into ImageBuffer (Microsoft.Graphics.Imaging).
            var imageBuffer = CreateImageBufferMethod!.Invoke(null, new object[] { bitmap })
                ?? throw new InvalidOperationException(
                    $"{CreateImageBufferMethod.Name} returned null");

            // RecognizeTextFromImage has both a 1-arg and a 2-arg overload
            // (the latter takes TextRecognizerOptions). Prefer the 2-arg form
            // when TextRecognizerOptions is resolvable; fall back to 1-arg
            // for older Windows App SDK builds that only expose that one.
            MethodInfo? recognizeMethod = null;
            object?[] invokeArgs;

            if (TextRecognizerOptionsType != null)
            {
                recognizeMethod = recognizer.GetType().GetMethod(
                    "RecognizeTextFromImage",
                    new[] { ImageBufferType!, TextRecognizerOptionsType });
            }

            if (recognizeMethod != null)
            {
                var options = Activator.CreateInstance(TextRecognizerOptionsType!)
                    ?? throw new InvalidOperationException(
                        "Failed to create TextRecognizerOptions");
                invokeArgs = new object[] { imageBuffer, options };
            }
            else
            {
                recognizeMethod = recognizer.GetType()
                    .GetMethod("RecognizeTextFromImage", new[] { ImageBufferType! })
                    ?? throw new InvalidOperationException(
                        "RecognizeTextFromImage not found on TextRecognizer");
                invokeArgs = new object[] { imageBuffer };
            }

            object recognizedText = recognizeMethod.Invoke(recognizer, invokeArgs)!;

            var lines = (IEnumerable)recognizedText.GetType()
                .GetProperty("Lines")!
                .GetValue(recognizedText)!;

            var blocks = new List<Dictionary<string, object>>();
            foreach (var line in lines)
            {
                var lineType = line.GetType();
                var lineText = (string)lineType.GetProperty("Text")!.GetValue(line)!;
                var words = (IEnumerable)lineType.GetProperty("Words")!.GetValue(line)!;

                // Vision's BoundingBox is already in pixel coordinates (no
                // normalization), so we just fold the 4 corners of each word
                // into a single line-level min/max rect.
                double minX = double.MaxValue, minY = double.MaxValue;
                double maxX = double.MinValue, maxY = double.MinValue;
                double sumConfidence = 0.0;
                int wordCount = 0;

                foreach (var word in words)
                {
                    var wordType = word.GetType();
                    var bbox = wordType.GetProperty("BoundingBox")?.GetValue(word);
                    if (bbox != null)
                    {
                        AccumulateBoundingBox(bbox, ref minX, ref minY, ref maxX, ref maxY);
                    }

                    var conf = wordType.GetProperty("Confidence")?.GetValue(word);
                    if (conf != null) sumConfidence += Convert.ToDouble(conf);
                    wordCount++;
                }

                if (wordCount == 0) continue;
                if (maxX <= minX || maxY <= minY) continue;

                blocks.Add(new Dictionary<string, object>
                {
                    ["text"] = lineText,
                    ["bbox"] = new int[]
                    {
                        (int)Math.Round(minX),
                        (int)Math.Round(minY),
                        (int)Math.Round(maxX),
                        (int)Math.Round(maxY)
                    },
                    // Vision exposes per-word confidence; report the line average.
                    ["confidence"] = sumConfidence / wordCount
                });
            }

            return blocks;
        }

        /// <summary>
        /// Walk the 4 corner fields of a Microsoft.Windows.Vision.BoundingBox
        /// and fold them into min/max pixel coordinates. Corners are exposed
        /// as Point-like structs (X/Y); we read them via reflection so we
        /// don't need a compile-time reference to the corner point type
        /// (PointInt32 vs Point varies across projection versions).
        /// </summary>
        private static void AccumulateBoundingBox(
            object bbox, ref double minX, ref double minY, ref double maxX, ref double maxY)
        {
            var bboxType = bbox.GetType();
            foreach (var cornerName in new[] { "TopLeft", "TopRight", "BottomLeft", "BottomRight" })
            {
                var corner = bboxType.GetField(cornerName)?.GetValue(bbox)
                          ?? bboxType.GetProperty(cornerName)?.GetValue(bbox);
                if (corner == null) continue;

                var cornerType = corner.GetType();
                double cx = GetCoordinate(corner, cornerType, "X");
                double cy = GetCoordinate(corner, cornerType, "Y");
                if (cx < minX) minX = cx;
                if (cy < minY) minY = cy;
                if (cx > maxX) maxX = cx;
                if (cy > maxY) maxY = cy;
            }
        }

        private static double GetCoordinate(object obj, Type type, string name)
        {
            var value = type.GetField(name)?.GetValue(obj)
                     ?? type.GetProperty(name)?.GetValue(obj);
            return value != null ? Convert.ToDouble(value) : 0.0;
        }

        /// <summary>
        /// Await an arbitrary IAsyncOperation&lt;T&gt; via the AsTask&lt;T&gt;
        /// extension on WindowsRuntimeSystemExtensions. T is the operation's
        /// result type, recovered by reflection so we can await without a
        /// compile-time reference to the WinRT return type.
        /// </summary>
        private static async Task<object> AwaitIAsyncOperation(object asyncOp)
        {
            Type opType = asyncOp.GetType();
            Type iAsyncOpGeneric = opType.GetInterfaces()
                .FirstOrDefault(i => i.IsGenericType
                    && i.GetGenericTypeDefinition() == typeof(IAsyncOperation<>))
                ?? throw new InvalidOperationException(
                    $"Expected IAsyncOperation<T>, got {opType.FullName}");

            Type resultType = iAsyncOpGeneric.GetGenericArguments()[0];

            // Find AsTask<T>(IAsyncOperation<T>) — the 1-arg overload. There
            // are several AsTask overloads (with CancellationToken, with
            // progress callback, etc.) so filter by parameter count + type.
            var asTaskMethod = typeof(WindowsRuntimeSystemExtensions)
                .GetMethods(BindingFlags.Static | BindingFlags.Public)
                .FirstOrDefault(m => m.Name == "AsTask"
                    && m.IsGenericMethod
                    && m.GetParameters().Length == 1
                    && m.GetParameters()[0].ParameterType.IsGenericType
                    && m.GetParameters()[0].ParameterType.GetGenericTypeDefinition()
                        == typeof(IAsyncOperation<>))
                ?? throw new InvalidOperationException(
                    "WindowsRuntimeSystemExtensions.AsTask<T>(IAsyncOperation<T>) not found");

            Task task = (Task)asTaskMethod
                .MakeGenericMethod(resultType)
                .Invoke(null, new object[] { asyncOp })!;
            await task;
            return task.GetType().GetProperty("Result")!.GetValue(task)!;
        }

        // ================================================================
        // Engine 2: Windows.Media.Ocr (legacy, fallback)
        // ================================================================

        private static bool IsOcrEngineAvailable()
        {
            return OcrEngine.IsLanguageSupported(new Windows.Globalization.Language("zh-Hans"))
                || OcrEngine.IsLanguageSupported(new Windows.Globalization.Language("zh-Hant"))
                || OcrEngine.IsLanguageSupported(new Windows.Globalization.Language("en-US"));
        }

        private static async Task<List<Dictionary<string, object>>> RecognizeWithOcrEngineAsync(
            SoftwareBitmap bitmap)
        {
            // Match the macOS core's language preference: Chinese first, English
            // last. SanCask is a Chinese medical records app — Chinese must be
            // preferred even if the user's Windows profile lists English first
            // (TryCreateFromUserProfileLanguages picks the first profile lang).
            OcrEngine engine = null;
            foreach (var tag in new[] { "zh-Hans-CN", "zh-Hans", "zh-CN",
                                        "zh-Hant", "zh-TW", "en-US" })
            {
                var lang = new Windows.Globalization.Language(tag);
                if (!OcrEngine.IsLanguageSupported(lang)) continue;
                engine = OcrEngine.TryCreateFromLanguage(lang);
                if (engine != null) break;
            }
            engine ??= OcrEngine.TryCreateFromUserProfileLanguages();
            if (engine == null)
            {
                throw new InvalidOperationException(
                    "No OCR language pack installed. Install Chinese + English " +
                    "language packs via Windows Settings > Time & Language.");
            }

            var result = await engine.RecognizeAsync(bitmap);

            var blocks = new List<Dictionary<string, object>>();
            foreach (var line in result.Lines)
            {
                // WinRT's OcrWord.BoundingRect is a Rect (X, Y, Width, Height)
                // in pixel coordinates from the top-left of the decoded bitmap —
                // no normalization and no Y-flip needed (unlike Apple Vision's
                // normalized [0,1] bottom-left-origin coords). Union all word
                // rects in the line into one [x1, y1, x2, y2] pixel bbox.
                double minX = double.MaxValue, minY = double.MaxValue;
                double maxX = double.MinValue, maxY = double.MinValue;
                foreach (var word in line.Words)
                {
                    var rect = word.BoundingRect;
                    minX = Math.Min(minX, rect.X);
                    minY = Math.Min(minY, rect.Y);
                    maxX = Math.Max(maxX, rect.X + rect.Width);
                    maxY = Math.Max(maxY, rect.Y + rect.Height);
                }

                if (maxX <= minX || maxY <= minY) continue;

                blocks.Add(new Dictionary<string, object>
                {
                    ["text"] = line.Text,
                    ["bbox"] = new int[]
                    {
                        (int)Math.Round(minX),
                        (int)Math.Round(minY),
                        (int)Math.Round(maxX),
                        (int)Math.Round(maxY)
                    },
                    // WinRT OcrResult doesn't expose per-line confidence.
                    ["confidence"] = 1.0
                });
            }

            return blocks;
        }

        // ----------------------------------------------------------------
        // Reflection helpers
        // ----------------------------------------------------------------

        /// <summary>
        /// Locate a WinRT-projected type by namespace + name + assembly.
        /// Tries the assembly-qualified name with ContentType=WindowsRuntime
        /// (classic WinMD projection) first, then without it (CsWinRT), then
        /// falls back to scanning already-loaded assemblies.
        /// </summary>
        private static Type? FindWinrtType(string namespaceName, string typeName, string assemblyName)
        {
            string fullName = $"{namespaceName}.{typeName}";
            var t = Type.GetType($"{fullName}, {assemblyName}, ContentType=WindowsRuntime");
            if (t != null) return t;
            t = Type.GetType($"{fullName}, {assemblyName}");
            if (t != null) return t;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                t = asm.GetType(fullName);
                if (t != null) return t;
            }
            return null;
        }

        // ================================================================
        // PaddleOCR cls rotation detection
        // ================================================================

        /// <summary>
        /// Detect text rotation (0° vs 180°) in an image using the PaddleOCR
        /// cls direction classifier. The cls model is loaded lazily from
        /// models/cls/ch_ppocr_mobile_v2.0_cls.onnx under the app directory.
        /// </summary>
        /// <param name="imagePath">Absolute filesystem path to the image.</param>
        /// <returns>0 = upright (0°), 1 = upside-down (180°).
        /// Always returns 0 on any error (graceful degradation — caller
        /// proceeds with OCR on the original image).</returns>
        private async Task<int> DetectRotation(string imagePath)
        {
            try
            {
                // Lazy-load cls model once. _clsAttempted guards against
                // repeated filesystem hits after the first attempt (whether
                // the model loaded successfully or not).
                if (clsHandle == IntPtr.Zero && !_clsAttempted)
                {
                    _clsAttempted = true;
                    string modelPath = Path.Combine(
                        AppContext.BaseDirectory,
                        "models", "cls", "ch_ppocr_mobile_v2.0_cls.onnx");
                    if (!File.Exists(modelPath))
                    {
                        return 0;  // No model bundled — skip detection.
                    }
                    clsHandle = sancask_cls_create(modelPath);
                    if (clsHandle == IntPtr.Zero)
                    {
                        return 0;  // Model load failed — graceful degradation.
                    }
                }

                // Already attempted and failed to load — don't retry.
                if (clsHandle == IntPtr.Zero)
                {
                    return 0;
                }

                // Decode the image as RGBA8 pixels. WinRT's PixelDataProvider
                // hands back a byte[] directly via DetachedPixelData — no
                // buffer locking required. We then strip the alpha channel to
                // get the HWC uint8 RGB layout that sancask_cls_classify expects.
                var file = await StorageFile.GetFileFromPathAsync(imagePath);
                using var stream = await file.OpenAsync(FileAccessMode.Read);
                var decoder = await BitmapDecoder.CreateAsync(stream);

                int width = (int)decoder.PixelWidth;
                int height = (int)decoder.PixelHeight;
                if (width <= 0 || height <= 0)
                {
                    return 0;
                }

                var pixelProvider = await decoder.GetPixelDataAsync(
                    BitmapPixelFormat.Rgba8,
                    BitmapAlphaMode.Ignore,
                    new BitmapTransform(),
                    ExifOrientationMode.IgnoreExifOrientation,
                    ColorManagementMode.DoNotColorManage);
                byte[] pixels = pixelProvider.DetachedPixelData;

                // Strip alpha: RGBA (4 bytes/px) -> RGB (3 bytes/px), HWC layout.
                byte[] rgb = new byte[width * height * 3];
                int srcLen = Math.Min(pixels.Length, width * height * 4);
                for (int i = 0, j = 0; i + 2 < srcLen; i += 4, j += 3)
                {
                    rgb[j] = pixels[i];
                    rgb[j + 1] = pixels[i + 1];
                    rgb[j + 2] = pixels[i + 2];
                }

                int result = sancask_cls_classify(clsHandle, rgb, width, height);
                return result == 1 ? 1 : 0;
            }
            catch
            {
                // Any failure (file not found, decoder error, P/Invoke fault)
                // is treated as "upright" — caller proceeds with original image.
                return 0;
            }
        }

        // ----------------------------------------------------------------
        // IDisposable — release the native cls handle.
        // ----------------------------------------------------------------

        /// <summary>
        /// Release the native cls engine handle. Safe to call multiple times.
        /// After Destroy()/Dispose(), the instance can still be used — the cls
        /// model will simply be reloaded on the next DetectRotation call.
        /// </summary>
        public void Destroy() => Dispose(true);

        public void Dispose()
        {
            Dispose(true);
            GC.SuppressFinalize(this);
        }

        ~SanCaskOcrCore()
        {
            Dispose(false);
        }

        protected virtual void Dispose(bool disposing)
        {
            if (clsHandle != IntPtr.Zero)
            {
                sancask_cls_destroy(clsHandle);
                clsHandle = IntPtr.Zero;
                _clsAttempted = false;
            }
        }
    }
}
