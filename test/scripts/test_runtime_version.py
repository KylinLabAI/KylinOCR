#!/usr/bin/env python3
"""Regression tests for the single-sourced inference runtime version (TODO-011).

The plan (sdk-wrapper-e2e-plan.md §2.4, risk R-05) records mixed ONNX Runtime
versions per platform as a source of result drift. `scripts/build.py` now owns
ONE table (`RUNTIME_VERSION` + `RUNTIME_VERSION_EXCEPTIONS`), `package` records
it in `<product>.json`, and C01 fails when the runtime a run exposes is not the
pinned one. These tests pin all four links:

1. the table resolves one version per platform, with iOS as the documented
   exception (the pod archive stops at 1.18.0 upstream);
2. a build refuses a VISIBLE runtime whose version differs, and does not guess
   when the install path carries no version;
3. product metadata records the version additively and only for native slices;
4. every workflow literal agrees with the table, and C01 fails on a mismatch.

Stdlib only, no toolchain, no network, no build:

    python3 test/scripts/test_runtime_version.py
"""

import contextlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"
HARNESS = REPO_ROOT / "test" / "e2e" / "run_e2e.py"


def _load(path, name):
    """Import a script without writing `__pycache__` into the repo tree."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build = _load(BUILD_SCRIPT, "kylinocr_build_runtime")
harness = _load(HARNESS, "kylinocr_run_e2e_runtime")


class VersionTableTests(unittest.TestCase):
    def test_one_version_covers_every_non_ios_platform(self):
        for slug in ("darwin-arm64", "darwin-x64", "linux-x64", "linux-arm64",
                     "windows-x64", "android-arm64", "ohos-arm64"):
            with self.subTest(platform=slug):
                self.assertEqual(build.runtime_version_for(slug), build.RUNTIME_VERSION)

    def test_ios_is_the_one_recorded_exception(self):
        for slug in ("ios-arm64", "ios-sim-arm64", "ios-sim-x64"):
            with self.subTest(platform=slug):
                self.assertEqual(build.runtime_version_for(slug), "1.18.0")
        # Exactly ONE exception value: a second exception would mean the table
        # has quietly become several versions again.
        self.assertEqual(set(build.RUNTIME_VERSION_EXCEPTIONS.values()), {"1.18.0"})
        self.assertLess(build.RUNTIME_VERSION_EXCEPTIONS["ios-arm64"],
                        build.RUNTIME_VERSION)

    def test_the_runtime_name_is_recorded_once(self):
        self.assertEqual(build.RUNTIME_NAME, "onnxruntime")


class ProvisionedVersionTests(unittest.TestCase):
    def test_archive_root_and_flat_library_are_both_read(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = root / "onnxruntime-osx-arm64-1.28.0" / "lib"
            archive.mkdir(parents=True)
            self.assertEqual(build.provisioned_runtime_versions(archive.as_posix()),
                             {"1.28.0"})
            flat = root / "flat"
            flat.mkdir()
            (flat / "libonnxruntime.1.28.0.dylib").write_bytes(b"")
            self.assertEqual(build.provisioned_runtime_versions(flat.as_posix()),
                             {"1.28.0"})
            # Linux flat installs soname the version AFTER the suffix.
            (flat / "libonnxruntime.so.1.28.0").write_bytes(b"")
            self.assertEqual(build.provisioned_runtime_versions(flat.as_posix()),
                             {"1.28.0"})
            android = root / "onnxruntime-android-1.28.0" / "jni" / "arm64-v8a"
            android.mkdir(parents=True)
            self.assertEqual(build.provisioned_runtime_versions(android.as_posix()),
                             {"1.28.0"})

    def test_a_generic_directory_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "onnxruntime"
            (root / "lib").mkdir(parents=True)
            self.assertEqual(build.provisioned_runtime_versions((root / "lib").as_posix()),
                             set())

    def test_a_neighbouring_package_is_not_mistaken_for_the_runtime(self):
        # Real trees carry `onnxruntime-genai-<ver>` beside the runtime; a loose
        # regex would report that version and fail an otherwise correct build.
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "onnxruntime-genai-0.4.0").mkdir()
            self.assertEqual(build.provisioned_runtime_versions(root.as_posix()), set())
            self.assertEqual(build.provisioned_runtime_versions((root / "onnxruntime-genai-0.4.0").as_posix()), set())

    def test_several_runtimes_in_one_library_directory_are_all_reported(self):
        # Homebrew keeps every installed runtime in one lib dir; the pinned one
        # merely has to be present.
        with tempfile.TemporaryDirectory() as raw:
            lib = Path(raw) / "lib"
            lib.mkdir()
            (lib / "libonnxruntime.1.18.1.dylib").write_bytes(b"")
            (lib / "libonnxruntime.1.28.0.dylib").write_bytes(b"")
            self.assertEqual(build.provisioned_runtime_versions(lib.as_posix()),
                             {"1.18.1", "1.28.0"})
            with contextlib.redirect_stdout(io.StringIO()):
                build._check_runtime_version("darwin-arm64", lib.as_posix(), "")

    def test_a_visible_mismatch_fails_the_build(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "onnxruntime-android-1.19.2"
            root.mkdir()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    build._check_runtime_version("android-arm64", root.as_posix(), "")

    def test_a_matching_or_invisible_version_builds(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "onnxruntime-android-1.28.0"
            root.mkdir()
            with contextlib.redirect_stdout(io.StringIO()):
                build._check_runtime_version("android-arm64", root.as_posix(), "")
            generic = Path(raw) / "onnxruntime" / "lib"
            generic.mkdir(parents=True)
            with contextlib.redirect_stdout(io.StringIO()):
                build._check_runtime_version("android-arm64", generic.as_posix(), "")


class MetadataTests(unittest.TestCase):
    def _write(self, slug):
        tmp = tempfile.TemporaryDirectory(prefix="kylinocr-ort-meta-")
        self.addCleanup(tmp.cleanup)
        staging = Path(tmp.name)
        (staging / "lib").mkdir()
        (staging / "lib" / "libkylin_ocr.dylib").write_bytes(b"core")
        with contextlib.redirect_stdout(io.StringIO()):
            build.write_product_metadata(staging, slug, "9.9.9")
        return json.loads((staging / (build.PRODUCT + ".json")).read_text("utf-8"))

    def test_a_native_slice_records_the_runtime(self):
        meta = self._write("darwin-arm64")
        self.assertEqual(meta["runtime"],
                         {"name": build.RUNTIME_NAME, "version": build.RUNTIME_VERSION})
        # Additive: the pre-existing fields are untouched.
        self.assertEqual(meta["product"], build.PRODUCT)
        self.assertEqual(meta["version"], "9.9.9")
        self.assertEqual(meta["platforms"], ["darwin-arm64"])
        self.assertEqual([entry["path"] for entry in meta["files"]],
                         ["lib/libkylin_ocr.dylib"])

    def test_the_ios_slice_records_its_exception(self):
        meta = self._write("ios-arm64")
        self.assertEqual(meta["runtime"]["version"], "1.18.0")

    def test_an_any_asset_records_no_runtime(self):
        # Source/`-any` packages vendor no native runtime, so older readers must
        # see exactly the previous document.
        self.assertNotIn("runtime", self._write("any"))


class WorkflowTableTests(unittest.TestCase):
    """Every version literal a lane downloads must come from the one table."""

    # (pattern, family) — family picks the slug whose table value applies.
    RULES = (
        (re.compile(r"onnxruntime-android-(?:\w+-)*?(\d+\.\d+\.\d+)"), "android-arm64"),
        (re.compile(r"onnxruntime-android/(\d+\.\d+\.\d+)/"), "android-arm64"),
        (re.compile(r"onnxruntime-ios-(\d+\.\d+\.\d+)"), "ios-arm64"),
        (re.compile(r"pod-archive-onnxruntime-mobile-c-(\d+\.\d+\.\d+)"), "ios-arm64"),
        (re.compile(r"onnxruntime-(?:osx|win|linux|ohos)[^/\\\s\"']*?-(\d+\.\d+\.\d+)"),
         "darwin-arm64"),
        (re.compile(r"gh release download v(\d+\.\d+\.\d+)"), "darwin-arm64"),
        (re.compile(r"^(\s*)([A-Z_]*ORT_VERSION)=\"(\d+\.\d+\.\d+)\"", re.MULTILINE),
         "variable"),
    )

    def _families(self, text):
        found = []
        for pattern, family in self.RULES:
            for match in pattern.finditer(text):
                if family != "variable":
                    found.append((pattern.pattern, match.group(1), family))
                    continue
                name, version = match.group(2), match.group(3)
                if "IOS" in name:
                    resolved = "ios-arm64"
                elif "ANDROID" in name:
                    resolved = "android-arm64"
                else:
                    resolved = "darwin-arm64"
                found.append((name, version, resolved))
        return found

    def test_every_lane_literal_matches_the_table(self):
        files = sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))
        files += sorted((REPO_ROOT / ".woodpecker").glob("*.yaml"))
        self.assertTrue(files, "no workflow files found — the scan is blind")
        seen = set()
        failures = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            for label, version, family in self._families(text):
                seen.add(family)
                expected = build.runtime_version_for(family)
                if version != expected:
                    failures.append("%s: %s pins %s, table says %s"
                                    % (path.name, label, version, expected))
        self.assertEqual(failures, [])
        self.assertEqual(seen, {"android-arm64", "ios-arm64", "darwin-arm64"},
                         "the scan no longer covers all three families")

    def test_every_install_directory_literal_carries_a_version(self):
        # A lane that pointed at `~/dev-tools/onnxruntime-android` would make the
        # build-time check silently vacuous (no visible version) — the negative
        # half of the drift lock, not just the version-value half.
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")) + \
                sorted((REPO_ROOT / ".woodpecker").glob("*.yaml")):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"dev-tools[\\/]onnxruntime-([\w.\-]+)", text):
                self.assertRegex(match.group(1), r"\d+\.\d+\.\d+$",
                                 "%s installs from an unversioned directory"
                                 % path.name)

    def test_no_lane_still_pins_the_retired_versions(self):
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")) + \
                sorted((REPO_ROOT / ".woodpecker").glob("*.yaml")):
            text = path.read_text(encoding="utf-8")
            for retired in ("1.18.1", "1.19.2"):
                self.assertNotIn("onnxruntime-%s" % retired, text,
                                 "%s still installs onnxruntime-%s" % (path.name, retired))


class HarnessC01Tests(unittest.TestCase):
    """C01 carries the runtime identity: a mismatch is a fail, silence is not."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-ort-c01-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.capture = self.root / "capture.json"
        self.golden = self.root / "golden.json"
        self.out = self.root / "report.json"
        self.golden.write_text(json.dumps({
            "schema": harness.GOLDEN_SCHEMA,
            "source": "test",
            "cases": {"C01": {"libraries": 4, "symbols": 17, "failures": []}},
        }), encoding="utf-8")

    def _capture(self, runtime_version=None):
        raw = {
            "lang": "cpp",
            "platform": "darwin-arm64",
            "cases": [{"id": "C01", "status": "pass",
                       "detail": {"libraries": 4, "symbols": 17, "failures": []}}],
        }
        if runtime_version:
            raw["runtime"] = {"ort": {"name": build.RUNTIME_NAME,
                                      "version": runtime_version}}
        self.capture.write_text(json.dumps(raw), encoding="utf-8")

    def _main(self, expect, loader_dirs=()):
        argv = ["--report", str(self.capture), "--golden", str(self.golden),
                "--out", str(self.out), "--expect-runtime-version", expect]
        for directory in loader_dirs:
            argv += ["--loader-dir", str(directory)]
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(argv)
        return code, json.loads(self.out.read_text(encoding="utf-8"))

    def _c01(self, report):
        return next(case for case in report["cases"] if case["id"] == "C01")

    def test_a_matching_runtime_passes_c01(self):
        self._capture(build.RUNTIME_VERSION)
        _, report = self._main(build.RUNTIME_VERSION)
        self.assertEqual(self._c01(report)["status"], "pass")
        self.assertEqual(report["runtime"], {"expected": build.RUNTIME_VERSION,
                                             "observed": build.RUNTIME_VERSION,
                                             "source": "capture"})

    def test_a_stamped_mismatch_fails_c01(self):
        self._capture("1.18.1")
        code, report = self._main(build.RUNTIME_VERSION)
        c01 = self._c01(report)
        self.assertEqual(c01["status"], "fail")
        self.assertIn("1.18.1", c01["reason"])
        self.assertEqual(code, harness.EXIT_FAIL)

    def test_the_version_evidence_directory_is_evidence_too(self):
        self._capture()
        runtime = self.root / "onnxruntime-osx-arm64-1.19.2" / "lib"
        runtime.mkdir(parents=True)
        _, report = self._main(build.RUNTIME_VERSION, [runtime])
        c01 = self._c01(report)
        self.assertEqual(c01["status"], "fail")
        self.assertIn("version evidence", c01["reason"])
        self.assertEqual(report["runtime"]["observed"], "1.19.2")

    def test_several_evidence_runtimes_still_pass_when_the_pin_is_present(self):
        # Same rule as the build: a lib dir may hold several runtimes; only the
        # absence of the pinned one is a failure.
        self._capture()
        runtime = self.root / "lib"
        runtime.mkdir()
        (runtime / "libonnxruntime.1.18.1.dylib").write_bytes(b"")
        (runtime / "libonnxruntime.so.1.28.0").write_bytes(b"")
        _, report = self._main(build.RUNTIME_VERSION, [runtime])
        self.assertEqual(self._c01(report)["status"], "pass")
        self.assertEqual(report["runtime"]["observed"], build.RUNTIME_VERSION)

    def test_no_visible_version_does_not_invent_a_mismatch(self):
        self._capture()
        generic = self.root / "onnxruntime" / "lib"
        generic.mkdir(parents=True)
        _, report = self._main(build.RUNTIME_VERSION, [generic])
        self.assertEqual(self._c01(report)["status"], "pass")
        self.assertIsNone(report["runtime"]["observed"])

    def test_without_the_flag_nothing_is_asserted(self):
        self._capture("1.18.1")
        argv = ["--report", str(self.capture), "--golden", str(self.golden),
                "--out", str(self.out)]
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            harness.main(argv)
        report = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(self._c01(report)["status"], "pass")
        self.assertNotIn("runtime", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
