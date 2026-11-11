#!/usr/bin/env python3
"""KylinMask slice selection per target slug (TODO-017).

The iOS deliverable is one static XCFramework whose simulator half is built from
the build-stage-only slugs `ios-sim-arm64` / `ios-sim-x64`
(kylin-sdk-architecture.md §3.1). Those slugs used to resolve their KylinMask
dependency to the DEVICE slice (`lib/ios-arm64`): the same archive file name,
built against a different sysroot, so the mismatch could never be detected and
the package reported green.

These tests pin the replacement contract:

1. every slug consumes its OWN slice — a simulator slug never maps to the device
   slice, and restoring that fallback turns this suite red;
2. staging a simulator slug copies only `lib/<slug>/`, never a sibling;
3. an addressed package without the simulator slice stages nothing and fails
   closed — fatal under `--strict` with a message naming the upstream KylinMask
   publication, a logged `skip [cpp]` otherwise (ScriptContract §3.4).

MOCK NOTE: the KylinMask package here is a temp-dir fixture with byte-stub
archives. These tests prove SELECTION and failure behaviour, not a real
simulator link — the simulator half still needs KylinMask to publish
`ios-sim-*` slices, which no host can fabricate.

Fixtures live in the system temp folder; `scripts/build.py` is imported as a
module (bytecode writes disabled, as in test_binding_coverage.py).

    python3 test/scripts/test_kylinmask_slices.py
"""

import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"

# Every published/store slug that consumes a KylinMask slice, plus the
# build-stage-only simulator slugs the iOS package assembles on demand.
SLUGS = ("ios-arm64", "ios-sim-arm64", "ios-sim-x64", "darwin-arm64",
         "darwin-x64", "linux-x64", "windows-x64", "android-arm64",
         "ohos-arm64")


def _load_build_module():
    """Import scripts/build.py without leaving a `scripts/__pycache__/` behind."""
    spec = importlib.util.spec_from_file_location("kylinocr_build_script_slices",
                                                  str(BUILD_SCRIPT))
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

MOCK_LIB = "libkylinmask.a"


def _mock_kylinmask(root, slices):
    """A MOCK addressed KylinMask package: `lib/<slice>/libkylinmask.a`.

    Byte stubs only — every decision under test inspects paths and names, never
    archive contents.
    """
    (root / "include").mkdir(parents=True, exist_ok=True)
    (root / "include" / "kylinmask.hpp").write_text("// mock\n", encoding="utf-8")
    for slug in slices:
        slice_dir = root / "lib" / slug
        slice_dir.mkdir(parents=True, exist_ok=True)
        (slice_dir / MOCK_LIB).write_bytes(b"!<arch>\n")
        (slice_dir / "libkylinmask.dylib").write_bytes(b"\xcf\xfa\xed\xfe")
    return root


class SliceSelectionBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-km-slices-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        # Route the staging root into the temp tree so no build/ residue is
        # written into the repo during a unit run.
        original = build.BUILD_ROOT
        build.BUILD_ROOT = self.tmp / "build"
        self.addCleanup(setattr, build, "BUILD_ROOT", original)
        original_dry = build.DRY_RUN
        build.DRY_RUN = False
        self.addCleanup(setattr, build, "DRY_RUN", original_dry)


class TestSliceMapping(SliceSelectionBase):
    def test_every_slug_consumes_its_own_slice(self):
        for slug in SLUGS:
            self.assertEqual(build.kylinmask_slice_for(slug), slug,
                             "%s must consume its own KylinMask slice" % slug)

    def test_no_simulator_slug_maps_to_the_device_slice(self):
        for slug in build.IOS_SIM_SLUGS:
            self.assertNotEqual(build.kylinmask_slice_for(slug), "ios-arm64",
                                "%s must not borrow the device KylinMask slice" % slug)

    def test_mapping_table_never_cross_maps(self):
        for slug, slice_slug in build.KYLINMASK_SLICE_BY_PLATFORM.items():
            self.assertEqual(slice_slug, slug,
                             "the slice table maps %s to a sibling slice" % slug)

    def test_the_single_device_constant_is_gone(self):
        # The old IOS_KYLINMASK_SLICE constant WAS the cross-slice fallback;
        # keeping it around invites reinstating it.
        self.assertFalse(hasattr(build, "IOS_KYLINMASK_SLICE"))


class TestSimulatorStaging(SliceSelectionBase):
    def test_simulator_stages_only_its_own_slice(self):
        km = _mock_kylinmask(self.tmp / "km", ("ios-arm64", "ios-sim-arm64",
                                               "ios-sim-x64"))
        for slug in build.IOS_SIM_SLUGS:
            staged = build.cpp_scope_kylinmask(slug, km)
            self.assertNotEqual(staged, km,
                                "%s staged nothing although its slice exists" % slug)
            self.assertTrue((staged / "lib" / slug / MOCK_LIB).is_file(),
                            "%s did not stage lib/%s" % (slug, slug))
            self.assertFalse((staged / "lib" / "ios-arm64").exists(),
                             "%s staged the device slice" % slug)
            self.assertTrue((staged / "include" / "kylinmask.hpp").is_file(),
                            "%s did not stage the package headers" % slug)

    def test_device_staging_is_unchanged(self):
        km = _mock_kylinmask(self.tmp / "km", ("ios-arm64", "ios-sim-arm64"))
        staged = build.cpp_scope_kylinmask("ios-arm64", km)
        self.assertTrue((staged / "lib" / "ios-arm64" / MOCK_LIB).is_file())
        self.assertFalse((staged / "lib" / "ios-sim-arm64").exists())

    def test_missing_simulator_slice_returns_the_vendor_root(self):
        km = _mock_kylinmask(self.tmp / "km", ("ios-arm64",))
        for slug in build.IOS_SIM_SLUGS:
            self.assertEqual(build.cpp_scope_kylinmask(slug, km), km,
                             "%s must not stage a substitute slice" % slug)
        self.assertFalse((self.tmp / "build" / "kylinmask-staging").exists(),
                         "a missing slice must not create a staging tree")


class TestMissingSimulatorSliceFailsClosed(SliceSelectionBase):
    """Drive the real dependency check with a MOCK package (no toolchain)."""

    def _run(self, strict, platform_slug="ios-sim-arm64", slices=("ios-arm64",)):
        km = _mock_kylinmask(self.tmp / "km", slices)
        original_km = build._resolve_kylinmask_opt
        original_onnx = build._resolve_onnx_opt
        build._resolve_kylinmask_opt = lambda: km
        build._resolve_onnx_opt = lambda slug: (str(self.tmp / "onnx"),
                                                str(self.tmp / "onnx"))
        self.addCleanup(setattr, build, "_resolve_kylinmask_opt", original_km)
        self.addCleanup(setattr, build, "_resolve_onnx_opt", original_onnx)
        # `build_cpp_core_slice` records the resolved mobile ONNX dirs in the
        # environment; restore whatever the host had afterwards.
        saved = {name: os.environ.get(name)
                 for name in ("ONNXRUNTIME_LIBDIR", "ONNXRUNTIME_INCLUDE_DIR")}

        def _restore_env():
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        self.addCleanup(_restore_env)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            build.build_cpp_core_slice(platform_slug, "release", strict,
                                       root=self.tmp / "slice")
        return out.getvalue(), err.getvalue()

    def test_strict_message_cites_the_slice_and_the_device_substitution(self):
        captured = {}

        def _fail(message):
            captured["message"] = message
            raise SystemExit(1)

        original_fail = build.fail
        build.fail = _fail
        self.addCleanup(setattr, build, "fail", original_fail)
        with self.assertRaises(SystemExit):
            self._run(strict=True)
        message = captured.get("message", "")
        self.assertIn("ios-sim-arm64", message)
        self.assertIn("device", message.lower())
        self.assertIn("not a substitute", message.lower())
        self.assertIn("ios-arm64", message)

    def test_non_strict_skips_cpp_instead_of_linking_another_slice(self):
        out, err = self._run(strict=False)
        self.assertIn("skip [cpp]", out)
        self.assertIn("kylinmask (ios-sim-arm64)", out.lower())
        self.assertNotIn("Error:", err)
        # The skipped build must not have staged a substitute slice.
        self.assertFalse((self.tmp / "build" / "kylinmask-staging").exists())

    def test_simulator_only_package_is_still_addressed(self):
        # A package holding ONLY `lib/ios-sim-*` must not be mistaken for a flat
        # package: that classification SKIPS the per-slice dependency check and
        # lets the CMake `lib/*` glob pick a sibling slice (review finding).
        km = _mock_kylinmask(self.tmp / "km", ("ios-sim-arm64", "ios-sim-x64"))
        self.assertTrue(build._km_is_addressed(km))

    def test_device_build_cannot_borrow_a_simulator_only_package(self):
        captured = {}

        def _fail(message):
            captured["message"] = message
            raise SystemExit(1)

        original_fail = build.fail
        build.fail = _fail
        self.addCleanup(setattr, build, "fail", original_fail)
        with self.assertRaises(SystemExit):
            self._run(strict=True, platform_slug="ios-arm64",
                      slices=("ios-sim-arm64", "ios-sim-x64"))
        self.assertIn("KylinMask (ios-arm64)", captured.get("message", ""))


if __name__ == "__main__":
    unittest.main()
