#!/usr/bin/env python3
"""Regression tests for the sample capability map in `scripts/build.py` (TODO-007).

The plan (sdk-wrapper-e2e-plan §4.3/§4.4) names one sample directory per
platform+language cell. The case set is implemented once per language, so the
extra platform directories are thin consumers that delegate to that single
implementation. Two failure modes are worth pinning down:

1. A cell resolves to a directory that does not exist — `test` would fall through
   to "no runner" and a release could ship with that cell never having run.
2. A thin consumer points at a directory that does not exist (or at itself) —
   the delegation is the only thing the directory contains, so a stale target
   turns the cell into a silent no-op.

Stdlib only, no toolchain, no network, no build. Run it directly:

    python3 test/scripts/test_sample_matrix.py

It also runs at the end of `scripts/build.py test`, so CI exercises it on every
run.
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"
SAMPLES = REPO_ROOT / "samples"


def _load_build_module():
    """Import scripts/build.py without writing `__pycache__` into the repo tree."""
    spec = importlib.util.spec_from_file_location("kylinocr_build_script", str(BUILD_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build = _load_build_module()

# The plan's Tier A (§4.3) and Tier B (§4.4) desktop cells and the exact
# directory each must resolve to. Pinning the directory (not just "a directory
# exists") is what catches a wrong family key — e.g. `win/cpp` falling back to
# the Linux-named sample — which the original bug class was.
PLAN_DESKTOP_CELLS = {
    ("darwin-x64", "cpp"): "sampleMacCppTest",
    ("darwin-x64", "node"): "sampleMacNodeTest",
    ("darwin-x64", "rust"): "sampleMacRustTest",
    ("darwin-x64", "go"): "sampleMacGoTest",
    ("darwin-x64", "python"): "sampleMacPythonTest",
    ("darwin-x64", "dart"): "sampleMacDartTest",
    ("darwin-x64", "java"): "sampleMacJavaTest",
    ("darwin-x64", "swift"): "sampleMacSwiftTest",
    ("linux-x64", "cpp"): "sampleLinuxCppTest",
    ("linux-x64", "node"): "sampleWinNodeTest",
    ("linux-x64", "rust"): "sampleWinRustTest",
    ("linux-x64", "go"): "sampleLinuxGoTest",
    ("linux-x64", "python"): "sampleLinuxPythonTest",
    ("linux-x64", "dart"): "sampleMacDartTest",
    ("linux-x64", "java"): "sampleMacJavaTest",
    ("windows-x64", "cpp"): "sampleLinuxCppTest",
    ("windows-x64", "node"): "sampleWinNodeTest",
    ("windows-x64", "rust"): "sampleWinRustTest",
    ("windows-x64", "go"): "sampleWinGoTest",
    ("windows-x64", "python"): "sampleWinPythonTest",
    ("windows-x64", "dart"): "sampleMacDartTest",
    ("windows-x64", "java"): "sampleMacJavaTest",
}

# The overrides are the TODO-007 additions and nothing else; an accidental extra
# key would silently re-point a cell that already had a runner.
EXPECTED_OVERRIDES = {
    ("mac", "cpp"): "sampleMacCppTest",
    ("mac", "node"): "sampleMacNodeTest",
    ("mac", "rust"): "sampleMacRustTest",
    ("mac", "go"): "sampleMacGoTest",
    ("linux", "python"): "sampleLinuxPythonTest",
    ("linux", "go"): "sampleLinuxGoTest",
    ("win", "python"): "sampleWinPythonTest",
}

NAME_RE = re.compile(r"^sample(?:Mac|Linux|Win|Ios|Android|Ohos|Web)[A-Za-z]+Test$")

# The platform-named directories added by TODO-007 and the single language
# implementation each one delegates to. A thin consumer contains only an entry
# point, so a stale target is the whole failure mode.
THIN_CONSUMERS = {
    "sampleMacNodeTest": "sampleWinNodeTest",
    "sampleMacRustTest": "sampleWinRustTest",
    "sampleMacGoTest": "sampleWinGoTest",
    "sampleLinuxGoTest": "sampleWinGoTest",
    "sampleLinuxPythonTest": "sampleMacPythonTest",
    "sampleWinPythonTest": "sampleMacPythonTest",
    "sampleMacCppTest": "sampleLinuxCppTest",
}


class SampleMatrixTest(unittest.TestCase):
    def test_every_plan_cell_resolves_to_the_plan_directory(self):
        for (platform_slug, lang), expected in sorted(PLAN_DESKTOP_CELLS.items()):
            with self.subTest(platform=platform_slug, lang=lang):
                self.assertEqual(build.sample_dir(platform_slug, lang), expected)
                self.assertTrue((SAMPLES / expected).is_dir(),
                                "cell %s/%s resolved to missing %s"
                                % (platform_slug, lang, expected))

    def test_overrides_are_exactly_the_new_platform_cells(self):
        self.assertEqual(build.PLATFORM_SAMPLE_DIRS, EXPECTED_OVERRIDES)

    def test_sample_names_follow_the_plan_convention(self):
        names = set(build.SAMPLE_DIRS.values())
        names.update(build.PLATFORM_SAMPLE_DIRS.values())
        names.update(build.MOBILE_SAMPLES.values())
        for name in sorted(names):
            with self.subTest(sample=name):
                self.assertRegex(name, NAME_RE)

    def test_thin_consumers_delegate_to_an_existing_sibling(self):
        """Every override directory must exist and its runner must name its target."""
        self.assertEqual(set(THIN_CONSUMERS), set(build.PLATFORM_SAMPLE_DIRS.values()),
                         "the capability map and the thin-consumer set must agree")
        for name, target in sorted(THIN_CONSUMERS.items()):
            sample = SAMPLES / name
            with self.subTest(sample=name):
                self.assertTrue(sample.is_dir(), "%s is missing" % name)
                self.assertNotEqual(target, name, "%s delegates to itself" % name)
                self.assertTrue((SAMPLES / target).is_dir(),
                                "%s delegates to missing %s" % (name, target))
                runners = [p for p in sample.rglob("*")
                           if p.is_file() and p.name in
                           ("run.sh", "run.cmd", "main.py", "CMakeLists.txt")]
                self.assertTrue(runners, "%s has no runner" % name)
                text = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                                 for p in runners)
                self.assertIn(target, text,
                              "%s does not reference its implementation %s" % (name, target))

    def test_sample_runner_uses_the_platform_directory(self):
        root = Path("/tmp/kylinocr-sample-matrix")
        self.assertEqual(
            build.sample_runner(root, "darwin-x64", "cpp"),
            root / "obj" / "sample" / "bin" / "sampleMacCppTest")
        self.assertEqual(build.sample_runner(root, "linux-x64", "cpp"),
                         root / "obj" / "sample" / "bin" / "sampleLinuxCppTest")
        self.assertEqual(
            build.sample_runner(root, "darwin-x64", "node"),
            SAMPLES / "sampleMacNodeTest" / "run.sh")
        self.assertEqual(
            build.sample_runner(root, "windows-x64", "python"),
            SAMPLES / "sampleWinPythonTest" / "main.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
