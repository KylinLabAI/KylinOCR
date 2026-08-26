// test_runner.cs — unified test runner for Windows.
//
// Calls SanCaskOcrCore (our engine), NOT Windows.Media.Ocr directly.
// This verifies that OUR engine code works correctly.
//
// Output: single JSON object with both performance metrics AND recognized
// text (same format as macOS test_runner.swift).
//
// Compile (run_test.py does this automatically on Windows):
//   dotnet build test/runners/windows/test_runner.csproj -c Release \
//          -o %TEMP%\SanCask\windows_build
//
// Run:
//   %TEMP%\SanCask\windows_build\sancask_test_runner_windows.exe <image-path>
//
// Or build+run in one step:
//   dotnet run --project test/runners/windows/test_runner.csproj -- <image-path>

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using SanCask.OcrCore;

namespace SanCask.OcrTest
{
    class TestRunner
    {
        static int Main(string[] args)
        {
            if (args.Length < 1)
            {
                Console.Error.WriteLine("Usage: test_runner <image-path>");
                return 1;
            }
            string imagePath = args[0];

            if (!File.Exists(imagePath))
            {
                Console.Error.WriteLine($"Image not found: {imagePath}");
                return 2;
            }

            // --- Call OUR engine, not Windows.Media.Ocr directly ---
            var core = new SanCaskOcrCore();
            if (!core.IsAvailable())
            {
                Console.Error.WriteLine(
                    "OCR not available — install Chinese + English language packs " +
                    "via Windows Settings > Time & Language."
                );
                return 3;
            }

            var stopwatch = Stopwatch.StartNew();
            var blocks = core.RecognizeAsync(imagePath).GetAwaiter().GetResult();
            stopwatch.Stop();

            // Sort blocks by bbox y1 (top), then x1 (left) for reading order.
            blocks.Sort((a, b) =>
            {
                int ay = (int)((int[])a["bbox"])[1];
                int by = (int)((int[])b["bbox"])[1];
                if (Math.Abs(ay - by) > 5) return ay.CompareTo(by);
                int ax = (int)((int[])a["bbox"])[0];
                int bx = (int)((int[])b["bbox"])[0];
                return ax.CompareTo(bx);
            });

            // Compute metrics
            var confidences = new List<double>();
            var textLines = new List<string>();
            foreach (var block in blocks)
            {
                confidences.Add((double)block["confidence"]);
                textLines.Add((string)block["text"]);
            }

            int blockCount = confidences.Count;
            double minConf = blockCount > 0 ? double.MaxValue : 0;
            double maxConf = 0;
            double sumConf = 0;
            foreach (var c in confidences)
            {
                if (c < minConf) minConf = c;
                if (c > maxConf) maxConf = c;
                sumConf += c;
            }
            double avgConf = blockCount > 0 ? sumConf / blockCount : 0;

            // Get image dimensions
            int imageWidth = 0, imageHeight = 0;
            using (var img = System.Drawing.Image.FromFile(imagePath))
            {
                imageWidth = img.Width;
                imageHeight = img.Height;
            }

            var result = new
            {
                platform = "Windows",
                engine = "SanCaskOcrCore",
                image_path = imagePath,
                image_width = imageWidth,
                image_height = imageHeight,
                latency_ms = stopwatch.ElapsedMilliseconds,
                blocks = blockCount,
                min_conf = minConf,
                max_conf = maxConf,
                avg_conf = avgConf,
                text = string.Join("\n", textLines)
            };

            var options = new JsonSerializerOptions { WriteIndented = true };
            Console.WriteLine(JsonSerializer.Serialize(result, options));
            return 0;
        }
    }
}
