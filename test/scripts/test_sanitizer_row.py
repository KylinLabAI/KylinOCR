"""Contract for the ThreadSanitizer row (TODO-016, plan §5.3).

These are STATIC assertions plus the pure `sanitizer_flag()` helper. The
instrumented run itself needs a Linux toolchain and is executed by the
`linux-x64` row of `.github/workflows/ci.yml`; nothing here claims that run
happened — a local macOS check can only prove the wiring and the fail-closed
guard.
"""

import contextlib
import importlib.util
import io
import re
import subprocess
import sys
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = SDK_ROOT / "scripts" / "build.py"
CI = SDK_ROOT / ".github" / "workflows" / "ci.yml"
CORE_CMAKE = SDK_ROOT / "core" / "local" / "CMakeLists.txt"


def _load_build():
    spec = importlib.util.spec_from_file_location("kylinocr_build_sanitizers", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


class SanitizerConfig(unittest.TestCase):
    def test_both_configs_are_declared(self):
        build = _load_build()
        self.assertIn("asan", build.CONFIGS)
        self.assertIn("tsan", build.CONFIGS)

    def test_flag_mapping(self):
        build = _load_build()
        self.assertEqual(build.sanitizer_flag("release", "linux-x64"), "")
        self.assertEqual(build.sanitizer_flag("asan", "linux-x64"), "address")
        self.assertEqual(build.sanitizer_flag("asan", "windows-x64"), "address")
        self.assertEqual(build.sanitizer_flag("tsan", "linux-x64"), "thread")

    def test_tsan_fails_closed_off_linux(self):
        """A silently uninstrumented green build is the failure mode to prevent."""
        build = _load_build()
        for slug in ("windows-x64", "ohos-arm64", "darwin-arm64", "darwin-x64",
                     "ios-arm64", "android-arm64", "any"):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit, msg=slug):
                    build.sanitizer_flag("tsan", slug)
            self.assertIn("needs a Linux target", stderr.getvalue(), slug)

    def test_cmake_does_not_hardcode_address_for_the_flag(self):
        text = CORE_CMAKE.read_text(encoding="utf-8")
        # `thread` must reach the compiler verbatim on the non-MSVC branch, and
        # the cache doc must advertise both names.
        self.assertIn("-fsanitize=${KYLIN_SANITIZE}", text)
        self.assertIn("address|thread", text)
        # A direct cmake invocation on MSVC must not silently build ASan when
        # TSan was requested.
        self.assertIn('NOT KYLIN_SANITIZE STREQUAL "address"', text)
        # Both C++ samples are instrumented alongside the core; a sample built
        # without the flag hides the process the concurrency cases run in.
        for sample in ("sampleLinuxCppTest", "sampleMacCppTest"):
            cmake = (SDK_ROOT / "samples" / sample / "CMakeLists.txt").read_text(encoding="utf-8")
            self.assertIn("-fsanitize=${KYLIN_SANITIZE}", cmake, sample)
            self.assertIn("is not supported by MSVC", cmake, sample)

    def test_subcommands_cannot_bypass_the_guard(self):
        """`test`/`package`/`publish` used to skip the config entirely (green)."""
        results = {}
        for command in ("test", "package", "publish"):
            results[command] = subprocess.run(
                [sys.executable, str(BUILD_SCRIPT), command,
                 "--config", "tsan", "--platform", "any"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=120)
            self.assertNotEqual(results[command].returncode, 0, command)
            self.assertIn("Error:", results[command].stderr, command)
        # package/publish name the verification-only rule; both are refused
        # before any instrumented byte could reach build/dist/.
        for command in ("package", "publish"):
            self.assertIn("verification-only", results[command].stderr, command)

    def test_tsan_requires_the_cpp_core(self):
        """A wrapper-only `--lang` would build nothing instrumented and go green."""
        completed = subprocess.run(
            [sys.executable, str(BUILD_SCRIPT), "build", "--config", "tsan",
             "--lang", "python", "--platform", "any"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("only instruments the cpp core", completed.stderr)


class TsanCiRow(unittest.TestCase):
    def test_row_is_guarded_to_linux_and_keeps_the_release_tree_clean(self):
        text = CI.read_text(encoding="utf-8")
        self.assertIn("TSan race check", text)
        self.assertIn("if: ${{ matrix.platform == 'linux-x64' }}", text)
        # Build + E2E both use the sanitizer config, and both write to the
        # separate tsan tree (never `build/dist/`, which is what gets published).
        self.assertEqual(len(re.findall(r"build\.py (?:build|test) --config tsan", text)), 2)
        self.assertIn("build/${{ matrix.platform }}/tsan", text)
        self.assertIn('CC: clang', text)
        self.assertIn('CXX: clang++', text)
        self.assertIn("TSAN_OPTIONS", text)
        # The publish job must not touch the instrumented tree.
        publish = text.split("publish-test-package:", 1)[-1]
        self.assertNotIn("--config tsan", publish)


if __name__ == "__main__":
    unittest.main()
