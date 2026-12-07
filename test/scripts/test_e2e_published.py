#!/usr/bin/env python3
"""Regression tests for the published-artifact gate (TODO-009, plan §5.2/§6.3).

The gate only means something if a green result cannot be produced from the
wrong bytes. These tests pin the three ways that could happen:

1. C15 accepts an unpinned or tampered download — the local stage is a
   different path and must never satisfy the packaged-consumption case.
2. C15 passes without evidence that the sample LOADED a core file listed in the
   verified package (`artifact.core` / `artifact.sha256`).
3. C16 scores a synthesized capture: only a capture pulled off the device,
   carrying the core identity of this run, may pass.

Stdlib only, no toolchain, no network, no build. Run it directly:

    python3 test/scripts/test_e2e_published.py
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS = REPO_ROOT / "test" / "e2e" / "run_e2e.py"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"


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


harness = _load(HARNESS, "kylinocr_run_e2e")
build = _load(BUILD_SCRIPT, "kylinocr_build_script")

PLATFORM = "darwin-arm64"
VERSION = "1.2.3"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class PublishedPackageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-c15-test-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _package(self, tamper=False, version=VERSION, platform=PLATFORM,
                 top_level=False):
        """Build a slice shaped like `build.py`'s package step.

        `kylinocr.json` lists every member with its digest, exactly as
        `_write_package_metadata` does, so "frozen install" can be exercised.
        """
        package = self.root / "package"
        lib = package / "lib" / platform
        lib.mkdir(parents=True)
        core = b"core-bytes"
        (lib / "libkylin_ocr.dylib").write_bytes(core)
        (lib / "libkylin_det.dylib").write_bytes(b"det-bytes")
        files = []
        for path in sorted(package.rglob("*")):
            if path.is_file():
                files.append({"path": path.relative_to(package).as_posix(),
                              "sha256": _digest(path.read_bytes())})
        (package / "kylinocr.json").write_text(json.dumps({
            "product": "kylinocr",
            "version": version,
            "platforms": [platform],
            "files": files,
        }), encoding="utf-8")
        if tamper:
            # Replace a member AFTER the manifest was written: the archive
            # digest still matches the pin, but the member does not.
            (lib / "libkylin_ocr.dylib").write_bytes(b"evil-bytes")
        archive = self.root / "slice.tar.gz"
        arcname = "package" if top_level else "."
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(package, arcname=arcname)
        return archive, _digest(archive.read_bytes())

    def test_verified_package_resolves_the_core_directory(self):
        archive, pinned = self._package()
        info, problem = harness._resolve_published(str(archive), pinned, VERSION)
        self.assertIsNone(problem)
        self.assertEqual(Path(info["lib_dir"]).name, PLATFORM)
        self.assertEqual(info["version"], VERSION)
        self.assertEqual(info["platforms"], [PLATFORM])
        self.assertEqual(info["sha256"], pinned)

    def test_single_top_level_prefix_is_accepted(self):
        archive, pinned = self._package(top_level=True)
        info, problem = harness._resolve_published(str(archive), pinned, VERSION)
        self.assertIsNone(problem)
        self.assertEqual(Path(info["lib_dir"]).name, PLATFORM)

    def test_unpinned_package_is_refused(self):
        archive, _ = self._package()
        info, problem = harness._resolve_published(str(archive), None, VERSION)
        self.assertIsNone(info)
        self.assertIn("unpinned", problem)

    def test_missing_version_pin_is_refused(self):
        archive, pinned = self._package()
        info, problem = harness._resolve_published(str(archive), pinned, "")
        self.assertIsNone(info)
        self.assertIn("unpinned", problem)

    def test_wrong_pin_is_refused(self):
        archive, _ = self._package()
        info, problem = harness._resolve_published(str(archive), "0" * 64, VERSION)
        self.assertIsNone(info)
        self.assertIn("does not match the pinned", problem)

    def test_version_mismatch_is_refused(self):
        archive, pinned = self._package()
        info, problem = harness._resolve_published(str(archive), pinned, "9.9.9")
        self.assertIsNone(info)
        self.assertIn("does not match the pinned", problem)

    def test_tampered_member_is_refused(self):
        archive, pinned = self._package(tamper=True)
        info, problem = harness._resolve_published(str(archive), pinned, VERSION)
        self.assertIsNone(info)
        self.assertIn("does not match its manifest digest", problem)

    def test_capture_core_must_come_from_the_manifest(self):
        archive, pinned = self._package()
        info, problem = harness._resolve_published(str(archive), pinned, VERSION)
        self.assertIsNone(problem)
        staged = {"artifact": {"core": "libkylin_ocr.dylib",
                               "sha256": _digest(b"core-bytes")}}
        matched, reason = harness._published_core_matches(staged, info)
        self.assertTrue(matched, reason)
        local = {"artifact": {"core": "libkylin_ocr.dylib",
                              "sha256": _digest(b"local-stage-bytes")}}
        matched, reason = harness._published_core_matches(local, info)
        self.assertFalse(matched)
        self.assertIn("not the published digest", reason)
        unknown = {"artifact": {"core": "libkylin_ocr.so",
                                "sha256": _digest(b"core-bytes")}}
        matched, reason = harness._published_core_matches(unknown, info)
        self.assertFalse(matched)
        self.assertIn("does not list", reason)


class PublishedGateTest(unittest.TestCase):
    """The CLI gate must fail, not skip, on a bad download (acceptance 4)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-c15-cli-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _package(self, extra_files=None):
        package = self.root / "package"
        lib = package / "lib" / PLATFORM
        lib.mkdir(parents=True, exist_ok=True)
        (lib / "libkylin_ocr.dylib").write_bytes(b"core-bytes")
        files = []
        for path in sorted(package.rglob("*")):
            if path.is_file():
                files.append({"path": path.relative_to(package).as_posix(),
                              "sha256": _digest(path.read_bytes())})
        files.extend(extra_files or [])
        (package / "kylinocr.json").write_text(json.dumps({
            "product": "kylinocr", "version": VERSION,
            "platforms": [PLATFORM], "files": files}), encoding="utf-8")
        archive = self.root / "slice.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(package, arcname=".")
        return archive, _digest(archive.read_bytes())

    def _argv(self, archive, pinned=None, version=VERSION):
        argv = ["--sample", str(self.root / "runner.py"),
                "--models", str(self.root / "models"),
                "--published", str(archive),
                "--published-version", version,
                "--out", str(self.root / "out" / "report.json")]
        if pinned is not None:
            argv += ["--published-sha256", pinned]
        return argv

    def _main(self, argv):
        with contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            return harness.main(argv)

    def test_unpinned_download_fails_the_gate(self):
        archive, _ = self._package()
        self.assertEqual(self._main(self._argv(archive)), harness.EXIT_FAIL)

    def test_wrong_pin_fails_before_the_runner_starts(self):
        archive, _ = self._package()
        self.assertEqual(self._main(self._argv(archive, "0" * 64)), harness.EXIT_FAIL)
        self.assertFalse((self.root / "out" / "report.json").exists())

    def test_published_and_report_are_mutually_exclusive(self):
        archive, pinned = self._package()
        argv = self._argv(archive, pinned)
        argv += ["--report", str(self.root / "capture.json")]
        self.assertEqual(self._main(argv), harness.EXIT_NO_RUNNER)

    def test_manifest_path_escape_is_refused(self):
        for unsafe in ("/etc/hostname", "../escaped.bin"):
            with self.subTest(path=unsafe):
                archive, pinned = self._package(
                    extra_files=[{"path": unsafe, "sha256": "0" * 64}])
                info, problem = harness._resolve_published(str(archive), pinned, VERSION)
                self.assertIsNone(info)
                self.assertIn("unsafe path", problem)


class MobileCaptureTest(unittest.TestCase):
    def _capture(self, lang="kotlin", platform="android-arm64",
                 core="libkylin_ocr.so", digest=None):
        return {
            "lang": lang,
            "platform": platform,
            "artifact": {"core": core,
                         "sha256": digest if digest is not None else _digest(b"core")},
        }

    def test_host_run_is_not_a_device_capture(self):
        status, reason, _ = harness._mobile_surface_result(
            self._capture(), "pass", device_capture=False, expect_core_sha256=None)
        self.assertEqual(status, "na")
        self.assertIn("not a device capture", reason)

    def test_pinned_run_rejects_a_capture_without_core_identity(self):
        raw = {"lang": "kotlin", "platform": "android-arm64", "artifact": {}}
        status, reason, _ = harness._mobile_surface_result(
            raw, "pass", device_capture=True,
            expect_core_sha256=_digest(b"core"))
        self.assertEqual(status, "fail")
        self.assertIn("no core identity", reason)

    def test_static_surface_without_a_pin_is_not_scored(self):
        # iOS links the core statically, so the device has no library to hash.
        # With no digest to pin the harness cannot tell a device capture from a
        # hand-written one, so the case stays `na` instead of claiming a pass.
        raw = {"lang": "swift", "platform": "ios-arm64", "artifact": {}}
        status, reason, _ = harness._mobile_surface_result(
            raw, "pass", device_capture=True, expect_core_sha256=None)
        self.assertEqual(status, "na")
        self.assertIn("cannot be distinguished", reason)

    def test_capture_from_another_core_fails(self):
        status, reason, _ = harness._mobile_surface_result(
            self._capture(), "pass", device_capture=True,
            expect_core_sha256=_digest(b"other-core"))
        self.assertEqual(status, "fail")
        self.assertIn("not from this device run", reason)

    def test_capture_must_have_loaded_the_core(self):
        status, reason, _ = harness._mobile_surface_result(
            self._capture(), "fail", device_capture=True,
            expect_core_sha256=_digest(b"core"))
        self.assertEqual(status, "fail")
        self.assertIn("C01 (load)", reason)

    def test_matching_device_capture_passes(self):
        status, reason, detail = harness._mobile_surface_result(
            self._capture(), "pass", device_capture=True,
            expect_core_sha256=_digest(b"core"))
        self.assertEqual(status, "pass", reason)
        self.assertEqual(detail, {"lang": "kotlin", "platform": "android-arm64"})

    def test_desktop_surface_is_not_applicable(self):
        status, _, _ = harness._mobile_surface_result(
            self._capture(lang="dart", platform="windows-x64"), "pass",
            device_capture=True, expect_core_sha256=None)
        self.assertEqual(status, "na")


class StagedCorePinTest(unittest.TestCase):
    def test_slice_layout_is_hashed(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-c16-test-") as tmp:
            root = Path(tmp)
            lib = root / "stage" / "lib" / "android-arm64"
            lib.mkdir(parents=True)
            (lib / "libkylin_ocr.so").write_bytes(b"android-core")
            self.assertEqual(build._staged_core_sha256(root, "android-arm64"),
                             _digest(b"android-core"))

    def test_flat_ios_layout_is_hashed(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-c16-test-") as tmp:
            root = Path(tmp)
            lib = root / "stage" / "lib"
            lib.mkdir(parents=True)
            (lib / "libkylin_ocr.a").write_bytes(b"ios-core")
            self.assertEqual(build._staged_core_sha256(root, "ios-arm64"),
                             _digest(b"ios-core"))

    def test_missing_core_returns_none(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-c16-test-") as tmp:
            self.assertIsNone(build._staged_core_sha256(Path(tmp), "ohos-arm64"))


class PublishedInputsTest(unittest.TestCase):
    def test_all_three_inputs_are_required(self):
        with mock.patch.dict(os.environ, {"KYLIN_PUBLISHED_ARTIFACT": "x"},
                             clear=False):
            for name in build.PUBLISHED_ENV[1:]:
                os.environ.pop(name, None)
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    build.published_inputs()

    def test_no_inputs_means_local_stage(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in build.PUBLISHED_ENV:
                os.environ.pop(name, None)
            self.assertIsNone(build.published_inputs())


class CleanEnvironmentTest(unittest.TestCase):
    def test_loader_env_never_injects_module_paths(self):
        with mock.patch.dict(os.environ, {
                "PATH": "/inherited",
                "DYLD_LIBRARY_PATH": "/injected",
                "LD_LIBRARY_PATH": "/injected",
                "KYLIN_ORT_LIBDIR": "/injected",
                "KYLIN_OCR_LIB_DIR": "/injected",
                "NODE_PATH": "/injected"}, clear=False):
            env = harness._loader_env("stage/lib", ["ort/lib", "crt/lib"])
        self.assertEqual(env["PATH"], "/inherited")
        for key in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH",
                    "KYLIN_ORT_LIBDIR", "KYLIN_OCR_LIB_DIR", "NODE_PATH"):
            self.assertNotIn(key, env)


if __name__ == "__main__":
    unittest.main(verbosity=2)
