# SanCask OCR Engine Test Automation

Unified test automation for `sancask_ocr_engine`. Verifies that **our engine**
(`SanCaskOcrCore`) works correctly — test runners call the engine, NOT the
system SDK directly. This catches bugs in our wrapper code, not just in the
underlying OCR API.

## Structure

```
test/
├── run_test.py                ← Unified runner (calls platform test_runner)
├── compare_text.py            ← Accuracy comparison (Levenshtein + char-set recall)
├── case_lists/
│   ├── regression.txt         ← Pre-merge case list (small, fast)
│   └── benchmark.txt          ← Weekly CI/CD case list (all testfiles)
├── runners/                   ← Platform test runners (all call SanCaskOcrCore)
│   ├── macos/test_runner.swift    ← core/native/macos/SanCaskOcrCore
│   ├── ios/test_runner.swift      ← core/native/ios/SanCaskOcrCore (on-device)
│   ├── windows/test_runner.cs     ← core/native/windows/SanCaskOcrCore
│   ├── android/test_runner.kt     ← core/native/android/SanCaskOcrCore (on-device)
│   └── ohos/test_runner.ets       ← core/native/ohos/SanCaskOcrCore (on-device)
└── testfiles/                 ← OCR test fixtures (images + labeled text only)
    ├── bingli_mz_1.jpg        ← Input image (OCR input)
    ├── bingli_mz_1.txt        ← Labeled text (OCR ground truth)
    └── ... (more test files)
```

**Note:** `testfiles/` contains only OCR-related fixtures: images
(`.jpg`/`.png`/`.jpeg`/`.pdf`) and labeled ground-truth text (`.txt`).
Structured extraction ground truth (`.expected.json`) belongs in
`sancask_field_extractor/test/testfiles/` — do NOT add `.expected.json`
files here.

## Two modes, same script

Both "regression" and "benchmark" use the same `run_test.py` — the only
difference is the case list. Each run produces both **performance metrics**
(latency, blocks, confidence) and **accuracy metrics** (if a `.txt` label exists).

| Mode | Case list | When | Purpose |
|------|-----------|------|---------|
| `regression` | `case_lists/regression.txt` (1 random file) | Before merge | Prevent accuracy regressions — fast (~10s) |
| `benchmark` | `case_lists/benchmark.txt` (all testfiles) | Weekly CI/CD | Track performance + accuracy across all fixtures |

## Quick start (macOS)

```bash
cd sancask_ocr_engine

# Pre-merge regression (fast, 1 file)
python3 test/run_test.py regression

# Weekly benchmark (all files)
python3 test/run_test.py benchmark

# Single file by name
python3 test/run_test.py bingli_mz_1

# Custom accuracy threshold
python3 test/run_test.py regression --threshold 0.90
```

Sample output:
```
--- Test: bingli_mz_1 ---
  latency=1916ms  blocks=25  avg_conf=0.760
  ✅ accuracy=0.9966 (threshold=0.85)
     sequential=0.1227  recall=0.9966  missing=5  extra=2

============================================
  Summary
============================================
  Total:     1
  Passed:    1
  Failed:    0
  No-label:  0 (performance only)
============================================
```

## What each run measures

Every test run calls `SanCaskOcrCore.recognize(imagePath)` and produces:

**Performance metrics:**
| Metric | Meaning |
|--------|---------|
| `latency_ms` | End-to-end time (image load → blocks returned) |
| `blocks` | Number of recognized text blocks |
| `min/max/avg_conf` | Per-block confidence statistics |

**Accuracy metrics** (only if `<name>.txt` label exists):
| Metric | Meaning |
|--------|---------|
| `sequential_accuracy` | Levenshtein-based (order-sensitive) |
| `char_set_recall` | Character-set recall (order-independent) |
| `accuracy` | `max(sequential, recall)` — pass/fail metric |

Pass/fail uses `max(sequential, recall)` ≥ threshold (default 0.85). Block
ordering is an engine artifact, not a recognition quality signal.

## Why call SanCaskOcrCore, not the system SDK directly?

The test runner calls `SanCaskOcrCore` — our engine wrapper. This verifies:
1. Our engine loads images correctly (NSImage/UIImage/BitmapFactory/etc.)
2. Our bbox coordinate conversion works (normalized → pixel)
3. Our output format (`text`/`bbox`/`confidence`) is correct
4. Our error handling doesn't silently swallow results

If we called VisionKit directly, we'd only test Apple's code, not ours.

## Platform support

| Platform | Runner | Runs from | Status |
|----------|--------|-----------|--------|
| macOS | `runners/macos/test_runner.swift` | `run_test.py` (Python) | ✅ Working |
| Windows | `runners/windows/test_runner.cs` | `run_test.py` (Python) | ⏳ Needs .NET SDK on Windows |
| iOS | `runners/ios/test_runner.swift` | Xcode test app (on-device) | ⏳ Needs iOS test target |
| Android | `runners/android/test_runner.kt` | `connectedAndroidTest` (on-device) | ⏳ Needs Android test module |
| HarmonyOS | `runners/ohos/test_runner.ets` | Hypium test (on-device) | ⏳ Needs HarmonyOS test module |

Desktop platforms (macOS, Windows) run directly from `run_test.py`.
Mobile platforms (iOS, Android, HarmonyOS) run on-device — the test runner
source files are compiled into the platform's test framework. See the header
comments in each file for setup instructions.

## Adding test cases

1. Add `<name>.jpg` (or `.png`/`.jpeg`/`.pdf`) to `test/testfiles/`
2. Add `<name>.txt` with the exact text shown in the image (one line per block)
3. Add `<name>` to `case_lists/benchmark.txt`
4. If it's a critical regression case, also add to `case_lists/regression.txt`
5. Run `python3 test/run_test.py <name>` to verify

**Do NOT add `.expected.json` files** to `test/testfiles/` — structured
extraction ground truth belongs in `sancask_field_extractor/test/testfiles/`.

## CI/CD integration

```yaml
# Pre-merge gate (fast)
- name: OCR regression test
  run: |
    cd sancask_ocr_engine
    python3 test/run_test.py regression --threshold 0.85

# Weekly benchmark (slow, all files)
- name: OCR weekly benchmark
  schedule:
    - cron: "0 3 * * 1"  # Monday 03:00 UTC
  run: |
    cd sancask_ocr_engine
    python3 test/run_test.py benchmark --threshold 0.85
```

Exit code: `0` if all pass, `1` if any accuracy check fails.
