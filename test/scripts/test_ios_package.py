#!/usr/bin/env python3
"""Offline packaging checks for the iOS static XCFramework (TODO-004 / F-03).

The iOS deliverable is ONE static `KylinOCR.xcframework` (device + simulator
slices) assembled by `scripts/build.py package --platform ios-arm64` — a dylib
inside an app bundle has no stable @rpath slot and the App Store forbids dynamic
loading of downloaded code (kylin-sdk-architecture.md §3.1). These tests pin the
assembly contract without a full toolchain matrix:

1. fail-closed guards — a missing device archive, a leftover dynamic library in
   the stage (the F-03 defect itself), or a missing xcodebuild must abort the
   package instead of shipping the defect;
2. the happy path — assembling REAL iOS-targeted per-arch archives (clang) into
   the tar.gz, and asserting the asset's shape: the whole `KylinOCR.xcframework`
   under `lib/ios-arm64/`, the public headers under `include/`, the package root
   documents plus the product metadata, a device (`ios-arm64`) and a fat simulator
   (`ios-arm64_x86_64-simulator`) slice, and a `.sha256` sidecar that matches.

The assembly is Xcode-bound; the guards are pure Python. A host without
xcodebuild (or a non-Darwin one) still runs the fail-closed checks with
byte-level stub archives, and skips only the compiled happy path — a skip must
never report a pass.

Fixtures live in the system temp folder; `scripts/build.py` is imported as a
module (with bytecode writes disabled, see test_binding_coverage.py).

    python3 test/scripts/test_ios_package.py
"""

import importlib.util
import hashlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"
VERSION = "v0.1.0"


def _load_build_module():
    """Import scripts/build.py as a module (it is a script, not a package).

    `sys.dont_write_bytecode` is forced for the duration so no
    `scripts/__pycache__/` lands in the repo tree (AGENTS.md "Runtime & Temp
    Files"); the same guard test_binding_coverage.py uses.
    """
    spec = importlib.util.spec_from_file_location("kylinocr_build_script_ios",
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

# The assembly is Xcode-bound; the guards are pure Python. A host without
# xcodebuild (or a non-Darwin one) still runs the fail-closed checks.
_HAVE_XCODE = sys.platform == "darwin" and bool(shutil.which("xcodebuild"))
_HAVE_CLANG = bool(shutil.which("clang"))


def _sdk(target):
    sdk = "iphonesimulator" if "simulator" in target else "iphoneos"
    return subprocess.run(["xcrun", "--sdk", sdk, "--show-sdk-path"],
                          check=True, capture_output=True, text=True).stdout.strip()


def _tiny_archive(directory, target, name, symbol):
    """Compile one C symbol for `target` and archive it into `<name>.a`."""
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / (name + ".c")
    source.write_text("int %s(void) { return 1; }\n" % symbol, encoding="utf-8")
    obj = directory / (name + ".o")
    run = subprocess.run(
        ["clang", "-c", "-isysroot", _sdk(target), "-target", target,
         "-o", str(obj), str(source)],
        check=False, capture_output=True, text=True)
    if run.returncode != 0:
        raise RuntimeError(run.stderr)
    archive = directory / (name + ".a")
    subprocess.run(["ar", "rcs", str(archive), str(obj)], check=True)
    return archive


def _fake_stage(root, archs=None, with_dylib=False, compiled=False):
    """Build a stage: per-module static archives + the include tree.

    By default the archives are byte-level stubs (a minimal `ar` header) —
    every guard only inspects FILE NAMES, so the fail-closed checks stay pure
    Python and run on any host (Linux/Windows CI included). `compiled=True`
    builds REAL iOS-targeted archives for the happy-path assembly, which
    `libtool` / `xcodebuild` must actually read.
    """
    lib = root / "stage" / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    if archs is None:
        archs = ("arm64-apple-ios",) * len(build.IOS_CORE_MODULES)
    for module, target in zip(build.IOS_CORE_MODULES, archs):
        archive = lib / ("libkylin_%s.a" % module)
        if compiled:
            _tiny_archive(lib, target, "libkylin_%s" % module,
                          "kylin_%s_create" % module)
        else:
            archive.write_bytes(b"!<arch>\n")
    if with_dylib:
        (lib / "libkylin_ocr.dylib").write_bytes(b"\xcf\xfa\xed\xfe")
    include = root / "stage" / "include" / "kylin"
    for module in build.IOS_CORE_MODULES:
        (include / module).mkdir(parents=True, exist_ok=True)
        (include / module / ("kylin_%s.h" % module)).write_text(
            "int kylin_%s_create(void);\n" % module, encoding="utf-8")
    return root


class TestIosPackageGuards(unittest.TestCase):
    """The packaging step must fail closed — never ship the F-03 shape.

    The guards only inspect file names, so these run on ANY host (no Xcode, no
    clang): a fail-closed gate that itself dies off-darwin would break
    `build.py test` on the Linux/Windows lanes.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-ios-pkg-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        # Route the simulator slugs' ensure_layout into the temp tree so no
        # build/ residue is written into the repo during a unit run.
        self._roots = {slug: self.tmp / slug for slug in build.IOS_SIM_SLUGS}
        self._roots["ios-arm64"] = self.tmp / "ios-arm64"
        original = build.ensure_layout
        build.ensure_layout = lambda slug, config: self._roots[slug]
        self.addCleanup(setattr, build, "ensure_layout", original)

    def _stage(self, name, archs=None, with_dylib=False):
        root = self._roots["ios-arm64"]
        shutil.rmtree(root, ignore_errors=True)
        _fake_stage(root, archs=archs, with_dylib=with_dylib)
        return root

    def test_missing_device_archive_fails_closed(self):
        root = self._roots["ios-arm64"]
        (root / "stage" / "lib").mkdir(parents=True)  # an empty stage
        with self.assertRaises(SystemExit):
            build.assemble_ios_xcframework(root, "release", VERSION, False)

    def test_stray_dylib_in_the_stage_fails_closed(self):
        # The F-03 defect itself: a dynamic library in the iOS stage must abort
        # the package, not ride along into the "static" asset.
        root = self._stage("stray", with_dylib=True)
        with self.assertRaises(SystemExit):
            build.assemble_ios_xcframework(root, "release", VERSION, False)

    def test_missing_xcodebuild_fails_closed(self):
        # A complete stage + staged sim slices, but no Xcode: fail closed with
        # the actionable message, never ship the loose archives.
        root = self._stage("noxcode")
        for slug, target in zip(build.IOS_SIM_SLUGS,
                                ("arm64-apple-ios-simulator",
                                 "x86_64-apple-ios-simulator")):
            _fake_stage(self._roots[slug])
        original = build.shutil.which
        build.shutil.which = lambda name, _orig=original: (
            None if name == "xcodebuild" else _orig(name))
        self.addCleanup(setattr, build.shutil, "which", original)
        with self.assertRaises(SystemExit):
            build.assemble_ios_xcframework(root, "release", VERSION, False)


@unittest.skipUnless(_HAVE_XCODE and _HAVE_CLANG,
                     "the XCFramework assembly needs macOS + xcodebuild; the "
                     "guards run on any host, the happy path does not")
class TestIosPackageAssembly(unittest.TestCase):
    """Assembling real iOS archives yields the documented asset shape."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-ios-asm-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self._roots = {slug: self.tmp / slug for slug in build.IOS_SIM_SLUGS}
        self._roots["ios-arm64"] = self.tmp / "ios-arm64"
        original = build.ensure_layout
        build.ensure_layout = lambda slug, config: self._roots[slug]
        self.addCleanup(setattr, build, "ensure_layout", original)

    def _stage_all(self):
        _fake_stage(self._roots["ios-arm64"], compiled=True)
        for slug, target in zip(build.IOS_SIM_SLUGS,
                                ("arm64-apple-ios-simulator",
                                 "x86_64-apple-ios-simulator")):
            _fake_stage(self._roots[slug],
                        archs=(target,) * len(build.IOS_CORE_MODULES),
                        compiled=True)

    def test_asset_is_one_static_xcframework_with_both_slices(self):
        self._stage_all()
        root = self._roots["ios-arm64"]
        build.assemble_ios_xcframework(root, "release", VERSION, False)
        core_tar = root / "pkg" / ("kylinocr-%s-ios-arm64.tar.gz" % VERSION)
        self.assertTrue(core_tar.is_file(), "the platform tarball was not staged")
        sidecar = core_tar.with_suffix(core_tar.suffix + ".sha256")
        self.assertTrue(sidecar.is_file(), "the sha256 sidecar was not written")
        self.assertEqual(
            sidecar.read_text(encoding="utf-8").split()[0],
            hashlib.sha256(core_tar.read_bytes()).hexdigest(),
            "the sidecar digest does not match the tarball")

        with tarfile.open(str(core_tar)) as tf:
            members = tf.getnames()
            # PackageConfig §6.2: the framework goes WHOLE under lib/<os>-<arch>/.
            prefix = "lib/ios-arm64/KylinOCR.xcframework"
            framework = [name for name in members if name.startswith(prefix)]
            self.assertTrue(framework, "no framework under %s in the asset" % prefix)
            for name in members:
                self.assertFalse(name.endswith(".dylib"),
                                 "a dynamic library shipped in the iOS asset: %s" % name)
            self.assertIn("kylinocr.json", members,
                          "the product metadata is missing from the asset")
            device = [name for name in framework
                      if name.startswith(prefix + "/ios-arm64/")]
            simulator = [name for name in framework
                         if name.startswith(prefix + "/ios-arm64_x86_64-simulator/")]
            self.assertTrue(device, "the framework carries no device slice")
            self.assertTrue(simulator, "the framework carries no simulator slice")
            archives = [name for name in members if name.endswith(".a")]
            self.assertEqual(len(archives), 2,
                             "exactly one static library per slice, got %s" % archives)
            self.assertTrue(any(name.endswith("/Headers/cls/kylin_cls.h")
                                for name in device),
                            "the device slice does not ship the module headers")


if __name__ == "__main__":
    unittest.main()
