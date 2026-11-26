# Kylin OCR Engine Test Automation

Unified test automation for `kylin_ocr`. Verifies that **our engine**
(`KylinOcrCore`) works correctly — test runners call the engine, NOT the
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
├── runners/                   ← Platform test runners (all call KylinOcrCore)
│   ├── macos/test_runner.swift    ← core/native/macos/KylinOcrCore
│   ├── ios/test_runner.swift      ← core/native/ios/KylinOcrCore (on-device)
│   ├── windows/test_runner.cs     ← core/native/windows/KylinOcrCore
│   ├── android/test_runner.kt     ← core/native/android/KylinOcrCore (on-device)
│   └── ohos/test_runner.ets       ← core/native/ohos/KylinOcrCore (on-device)
└── testfiles/
    ├── performance/           ← ocr_label approved dataset only
    │   ├── dataset.manifest.json / {base}.label.json / {base}.txt
    │   └── ... (images from the ocr_label export)
    └── e2e/                   ← all other OCR test fixtures
        └── ... (images + same-stem .txt labels discovered dynamically)
```

**Note:** `testfiles/performance/` holds only the LLM-labeled approved dataset
copied from `ocr_label/testfiles/output`. There is no human review gate: the
high-quality offline labeling tool writes `approved` labels and KylinOCR consumes
them as committed test fixtures. Every other OCR test fixture, including the
abstract C02–C18 golden files and the legacy image/label pairs, lives in
`testfiles/e2e/`. The two folders are not duplicated. Structured extraction
ground truth (`.expected.json`) belongs in
`kylin_field_extractor/test/testfiles/` — do NOT add `.expected.json` here.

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
cd kylin_ocr

# Pre-merge regression (fast, 1 file)
python3 test/run_test.py regression

# Weekly benchmark (all files)
python3 test/run_test.py benchmark

# List every discovered fixture in testfiles/performance/
python3 test/run_test.py --list

# Single file by name
python3 test/run_test.py <testfile_name>

# Custom accuracy threshold
python3 test/run_test.py regression --threshold 0.90
```

Sample output:
```
--- Test: <testfile_name> ---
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

Every test run calls `KylinOcrCore.recognize(imagePath)` and produces:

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

## Why call KylinOcrCore, not the system SDK directly?

The test runner calls `KylinOcrCore` — our engine wrapper. This verifies:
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

1. Add `<name>.jpg` (or `.png`/`.jpeg`) to `test/core/testfiles/performance/`
2. Add `<name>.txt` with the exact text shown in the image (one line per block)
3. `benchmark.txt` uses `ALL`, so no case-list edit is needed; `regression.txt` keeps
   `RANDOM`
4. Run `python3 test/run_test.py --list` to verify discovery
5. Run `python3 test/run_test.py <name>` for one fixture or `benchmark` for all

**Do NOT add `.expected.json` files** to `test/core/testfiles/performance/` — structured
extraction ground truth belongs in `kylin_field_extractor/test/testfiles/`.

## CI/CD integration

```yaml
# Pre-merge gate (fast)
- name: OCR regression test
  run: |
    cd kylin_ocr
    python3 test/run_test.py regression --threshold 0.85

# Weekly benchmark (slow, all files)
- name: OCR weekly benchmark
  schedule:
    - cron: "0 3 * * 1"  # Monday 03:00 UTC
  run: |
    cd kylin_ocr
    python3 test/run_test.py benchmark --threshold 0.85
```

Exit code: `0` if all pass, `1` if any accuracy check fails.
