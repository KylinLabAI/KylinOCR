#!/usr/bin/env python3
"""run_test.py — unified OCR test automation for kylin_ocr.

Runs the platform-native test runner (which calls KylinOcrCore — OUR
engine, not the system SDK directly) on a list of test images, collects
performance metrics + recognized text, and compares against labeled text
where available.

Both "regression" and "benchmark" use this same script — the only
difference is the case list:
  regression — 1 random file, run before merge. ~10s.
  benchmark  — all testfiles, run weekly in CI/CD. ~minutes.

Case lists support directives (no hardcoded file names):
  ALL       — auto-discover all image files in testfiles/
  RANDOM    — randomly pick 1 file
  RANDOM:N  — randomly pick N files
  <name>    — specific testfile basename

Usage:
  python3 run_test.py regression          # pre-merge: 1 random file
  python3 run_test.py benchmark           # weekly CI: all testfiles
  python3 run_test.py <testfile_name>    # single file by name
  python3 run_test.py regression --threshold 0.90   # custom accuracy threshold

Output:
  - Progress + summary printed to stderr
  - Exit code: 0 if all pass, 1 if any accuracy check fails, 2 if platform/compile error
"""

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# --- Paths ---
# Centralized layout: <repo>/test/core/run_test.py → repo root is two levels up.
SCRIPT_DIR = Path(__file__).resolve().parent
SDK_ROOT = SCRIPT_DIR.parent.parent
TESTFILES_DIR = SCRIPT_DIR / "testfiles" / "performance"
CASE_LISTS_DIR = SCRIPT_DIR / "case_lists"
IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png"]

# --- Temp directory (per AGENTS.md §9: {system-user-temp}/<app-name>/) ---
TEMP_DIR = Path(tempfile.gettempdir()) / "Kylin"


def staged_lib_dir():
    """`<repo>/build/<slug>/release/stage/lib` for the host, else the expected path.

    `scripts/build.py build --platform <slug> --lang cpp` is the single producer of
    the native libs; there is no second `dist/packages/` root any more.
    """
    slugs = {
        "darwin": ("darwin-arm64", "darwin-x64"),
        "linux": ("linux-x64", "linux-arm64"),
        "win32": ("windows-x64",),
    }.get(sys.platform, ())
    for slug in slugs:
        candidate = SDK_ROOT / "build" / slug / "release" / "stage" / "lib"
        if candidate.is_dir():
            return candidate
    fallback = {"darwin": "darwin-x64", "linux": "linux-x64"}.get(sys.platform, "windows-x64")
    return SDK_ROOT / "build" / fallback / "release" / "stage" / "lib"
TEMP_DIR.mkdir(parents=True, exist_ok=True)


def discover_all_cases():
    """Auto-discover all image files in testfiles/ (without extension)."""
    cases = []
    for ext in IMAGE_EXTENSIONS:
        for img in sorted(TESTFILES_DIR.glob(f"*{ext}")):
            cases.append(img.stem)
    return cases


def expand_case_list(list_file):
    """Expand case list directives: ALL, RANDOM, RANDOM:N, <name>."""
    if not list_file.is_file():
        print(f"Error: case list not found: {list_file}", file=sys.stderr)
        sys.exit(1)

    cases = []
    for raw_line in list_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#")[0].strip()  # strip comments + whitespace
        if not line:
            continue

        if line == "ALL":
            cases.extend(discover_all_cases())
        elif line == "RANDOM" or line.startswith("RANDOM:"):
            n = 1
            if line.startswith("RANDOM:"):
                n = int(line.split(":", 1)[1])
            all_cases = discover_all_cases()
            if not all_cases:
                print(f"Error: no image files found in {TESTFILES_DIR}", file=sys.stderr)
                sys.exit(1)
            n = min(n, len(all_cases))
            cases.extend(random.sample(all_cases, n))
        else:
            cases.append(line)
    return cases


def compile_runner():
    """Detect platform and compile the test runner binary.

    Returns (runner_bin_path, platform_name).
    """
    core_native_dir = SDK_ROOT / "core" / "native"

    if sys.platform == "darwin":
        runner_src = SCRIPT_DIR / "runners" / "macos" / "test_runner.swift"
        core_src = core_native_dir / "macos" / "KylinOcrCore.swift"
        runner_bin = TEMP_DIR / "kylin_test_runner_macos"

        # KylinOcrCore calls the kylin_cls C ABI (direction classifier) from
        # the C++ shared core. Link the staged libkylin_cls (scripts/build.py
        # installs it into build/<slug>/release/stage/lib) and add rpaths so the
        # runner can find it and its onnxruntime dependency at runtime.
        dist_lib = staged_lib_dir()
        cls_lib = dist_lib / "libkylin_cls.dylib"
        if not cls_lib.is_file():
            print(
                f"Error: {cls_lib} not found. Run "
                "`python3 scripts/build.py build --platform darwin-x64 --lang cpp` "
                "first to build and stage the core libraries.",
                file=sys.stderr,
            )
            sys.exit(2)

        print("Compiling macOS test runner...", file=sys.stderr)
        result = subprocess.run(
            [
                "swiftc", "-O", "-parse-as-library",
                "-framework", "Foundation",
                "-framework", "AppKit",
                "-framework", "Vision",
                "-L", str(dist_lib), "-lkylin_cls",
                "-Xlinker", "-rpath", "-Xlinker", str(dist_lib),
                "-Xlinker", "-rpath", "-Xlinker", "/usr/local/opt/onnxruntime/lib",
                str(core_src), str(runner_src),
                "-o", str(runner_bin),
            ],
            capture_output=True, text=True,
        )
        if result.stderr:
            for line in result.stderr.splitlines():
                if line.strip():
                    print(line, file=sys.stderr)
        print(f"Compiled: {runner_bin}", file=sys.stderr)
        return str(runner_bin), "macOS"

    elif sys.platform == "win32":
        project_file = SCRIPT_DIR / "runners" / "windows" / "test_runner.csproj"
        build_dir = TEMP_DIR / "windows_build"
        runner_bin = build_dir / "kylin_test_runner_windows.exe"

        # Find dotnet: try PATH first, then ~/tools/dotnet (AGENTS.md convention).
        dotnet = shutil.which("dotnet")
        if not dotnet:
            tools_dotnet = Path.home() / "tools" / "dotnet" / "dotnet.exe"
            if tools_dotnet.is_file():
                dotnet = str(tools_dotnet)
        if not dotnet:
            print("Error: 'dotnet' not found. Install .NET 8 SDK to $HOME/tools/dotnet", file=sys.stderr)
            print("       (or add dotnet to PATH) and re-run.", file=sys.stderr)
            sys.exit(2)

        # AppHost (the built .exe) locates the .NET runtime via DOTNET_ROOT, not
        # PATH. Set it explicitly when not already in the environment.
        dotnet_root = Path(dotnet).resolve().parent
        os.environ.setdefault("DOTNET_ROOT", str(dotnet_root))

        print("Compiling Windows test runner...", file=sys.stderr)
        result = subprocess.run(
            [dotnet, "build", str(project_file), "-c", "Release",
             "-o", str(build_dir), "--nologo"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode != 0:
            print(f"Error: dotnet build failed:\n{result.stderr}", file=sys.stderr)
            sys.exit(2)
        if result.stderr:
            for line in result.stderr.splitlines():
                if line.strip():
                    print(line, file=sys.stderr)
        print(f"Compiled: {runner_bin}", file=sys.stderr)
        return str(runner_bin), "Windows"

    elif sys.platform == "linux":
        print("Linux: no system OCR available in core/native/.", file=sys.stderr)
        print("Use core/local (PP-OCR v4 baseline) instead.", file=sys.stderr)
        sys.exit(2)

    else:
        print(f"Unsupported platform: {sys.platform}", file=sys.stderr)
        sys.exit(2)


def find_image_file(testcase):
    """Find the image file for a testcase (try jpg, jpeg, png)."""
    for ext in IMAGE_EXTENSIONS:
        img = TESTFILES_DIR / f"{testcase}{ext}"
        if img.is_file():
            return img
    return None


def run_single_test(runner_bin, testcase, threshold):
    """Run a single test case. Returns dict with results."""
    image_file = find_image_file(testcase)
    if image_file is None:
        print(f"⚠️  SKIP: {testcase} — no image found in {TESTFILES_DIR}", file=sys.stderr)
        return {"status": "skip"}

    label_file = TESTFILES_DIR / f"{testcase}.txt"
    print(f"--- Test: {testcase} ---", file=sys.stderr)

    # Run the test runner binary
    result = subprocess.run(
        [runner_bin, str(image_file)],
        capture_output=True, text=True,
    )
    result_json_str = result.stdout.strip()

    if not result_json_str:
        print("❌ FAIL: runner produced no output", file=sys.stderr)
        return {"status": "fail"}

    try:
        result_data = json.loads(result_json_str)
    except json.JSONDecodeError:
        print(f"❌ FAIL: invalid JSON from runner: {result_json_str[:100]}", file=sys.stderr)
        return {"status": "fail"}

    # Print performance summary
    latency = result_data.get("latency_ms", "?")
    blocks = result_data.get("blocks", "?")
    avg_conf = result_data.get("avg_conf", 0)
    if isinstance(avg_conf, (int, float)):
        print(f"  latency={latency}ms  blocks={blocks}  avg_conf={avg_conf:.3f}", file=sys.stderr)
    else:
        print(f"  latency={latency}ms  blocks={blocks}  avg_conf={avg_conf}", file=sys.stderr)

    # Accuracy comparison (if .txt label exists)
    if label_file.is_file():
        actual_text = result_data.get("text", "")
        actual_file = TEMP_DIR / "kylin_test_actual.txt"
        actual_file.write_text(actual_text, encoding="utf-8")

        compare_script = SCRIPT_DIR / "compare_text.py"
        cmp_result = subprocess.run(
            [sys.executable, str(compare_script), str(label_file), str(actual_file),
             "--threshold", str(threshold)],
            capture_output=True, text=True,
        )
        if cmp_result.returncode not in (0, 1):
            print(f"  ❌ compare_text.py failed: {cmp_result.stderr.strip()}", file=sys.stderr)
            return {"status": "fail"}

        try:
            acc_data = json.loads(cmp_result.stdout)
        except json.JSONDecodeError:
            print(f"  ❌ invalid JSON from compare_text.py", file=sys.stderr)
            return {"status": "fail"}

        accuracy = acc_data["accuracy"]
        passed = acc_data["pass"]

        if passed:
            print(f"  ✅ accuracy={accuracy:.4f} (threshold={threshold})", file=sys.stderr)
            print(
                f"     sequential={acc_data['sequential_accuracy']:.4f}  "
                f"recall={acc_data['char_set_recall']:.4f}  "
                f"missing={acc_data['missing_chars']}  extra={acc_data['extra_chars']}",
                file=sys.stderr,
            )
            return {"status": "pass"}
        else:
            print(f"  ❌ accuracy={accuracy:.4f} (threshold={threshold})", file=sys.stderr)
            print(
                f"     sequential={acc_data['sequential_accuracy']:.4f}  "
                f"recall={acc_data['char_set_recall']:.4f}  "
                f"missing={acc_data['missing_chars']}  extra={acc_data['extra_chars']}",
                file=sys.stderr,
            )
            return {"status": "fail"}
    else:
        print("  ⏭️  no .txt label — performance only", file=sys.stderr)
        return {"status": "pass", "no_label": True}


def print_help():
    """Print usage and available testfiles."""
    print(f"Usage: python3 {Path(__file__).name} <regression|benchmark|<testfile_name>> "
          "[--threshold 0.85] [--list]",
          file=sys.stderr)
    print("", file=sys.stderr)
    print("Modes:", file=sys.stderr)
    print("  regression  — pre-merge: 1 random file (case_lists/regression.txt)", file=sys.stderr)
    print("  benchmark   — weekly CI: all files (case_lists/benchmark.txt)", file=sys.stderr)
    print("  <name>      — single testfile (any basename found in testfiles/performance)", file=sys.stderr)
    print("  --list      — list every discovered testfile and label", file=sys.stderr)
    print("", file=sys.stderr)
    print(f"Available testfiles in {TESTFILES_DIR}:", file=sys.stderr)
    for name in discover_all_cases():
        label = TESTFILES_DIR / f"{name}.txt"
        if label.is_file():
            print(f"  {name}  (✅ has .txt label — accuracy measured)", file=sys.stderr)
        else:
            print(f"  {name}  (⚠️  no .txt label — performance only)", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(
        description="Unified OCR test automation for kylin_ocr.",
        usage="%(prog)s <regression|benchmark|<testfile_name>> [--threshold 0.85] [--list]",
        add_help=False,
    )
    parser.add_argument("mode", nargs="?", default=None,
                        help="regression | benchmark | <testfile_name>")
    parser.add_argument("--threshold", type=float, default=0.85,
                        help="Accuracy pass threshold (default: 0.85)")
    parser.add_argument("--list", action="store_true",
                        help="list every discovered testfile and exit")
    args = parser.parse_args()

    if args.list:
        print_help()
        sys.exit(0)

    if args.mode is None:
        print_help()
        sys.exit(1)

    # --- Resolve case list ---
    if args.mode == "regression":
        cases = expand_case_list(CASE_LISTS_DIR / "regression.txt")
    elif args.mode == "benchmark":
        cases = expand_case_list(CASE_LISTS_DIR / "benchmark.txt")
    else:
        cases = [args.mode]

    if not cases:
        print(f"Error: no test cases found for mode '{args.mode}'", file=sys.stderr)
        sys.exit(1)

    # --- Compile runner ---
    runner_bin, platform_name = compile_runner()

    if not (os.path.isfile(runner_bin) or os.path.islink(runner_bin)):
        print(f"Error: test runner binary not found at {runner_bin}", file=sys.stderr)
        sys.exit(2)

    # --- Print header ---
    print("", file=sys.stderr)
    print("============================================", file=sys.stderr)
    print("  Kylin OCR Engine Test", file=sys.stderr)
    print(f"  Mode: {args.mode} ({len(cases)} cases)", file=sys.stderr)
    print(f"  Platform: {platform_name}", file=sys.stderr)
    print(f"  Threshold: {args.threshold}", file=sys.stderr)
    print("============================================", file=sys.stderr)
    print("Cases:", file=sys.stderr)
    for testcase in cases:
        print(f"  {testcase}", file=sys.stderr)
    print("", file=sys.stderr)

    # --- Run tests ---
    pass_count = 0
    fail_count = 0
    skip_count = 0

    for testcase in cases:
        result = run_single_test(runner_bin, testcase, args.threshold)
        if result["status"] == "pass":
            pass_count += 1
            if result.get("no_label"):
                skip_count += 1
        elif result["status"] == "fail":
            fail_count += 1
        # "skip" = no image found, not counted as pass or fail
        print("", file=sys.stderr)

    # --- Summary ---
    print("============================================", file=sys.stderr)
    print("  Summary", file=sys.stderr)
    print("============================================", file=sys.stderr)
    print(f"  Total:     {len(cases)}", file=sys.stderr)
    print(f"  Passed:    {pass_count}", file=sys.stderr)
    print(f"  Failed:    {fail_count}", file=sys.stderr)
    print(f"  No-label:  {skip_count} (performance only)", file=sys.stderr)
    print("============================================", file=sys.stderr)

    sys.exit(1 if fail_count > 0 else 0)


if __name__ == "__main__":
    main()
