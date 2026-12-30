#!/usr/bin/env python3
"""Offline packaging checks for the two mobile-binding assets (TODO-006).

`build.py package` assembles the PLATFORM-BOUND mobile deliverables (the one
documented exception to the thin-wrapper rule — Android loads native code from
the APK's jniLibs, a HAP from its own package, so a thin `-any` form cannot
deliver them; KylinMask's package_bindings.py is the fleet precedent):

  * android-arm64 → `kylinocr-<version>-kotlin-android-arm64.aar` — the gradle
    wrapper AAR (manifest + classes.jar + jni bridge + libc++_shared) restaged
    with the staged core, ONNX Runtime and KylinMask merged into its jniLibs;
  * ohos-arm64 → `kylinocr-<version>-arkts-ohos-arm64.tar.gz` — the HAR module
    tree (`oh-package.json5` version-rewritten at pack time + `index.d.ts`) with
    the four CMake-built NAPI bridges, ONNX Runtime and KylinMask under
    `libs/arm64-v8a/`.

These tests pin the assembly contract without any mobile toolchain: the
fail-closed guards run on ANY host over pure-Python fixture trees, the happy
paths exercise the real assembler code over byte stubs, and the builder
blockers are observed as recorded skip lines (lenient tier) or hard exits
(--strict). A skip must never report a pass.

Fixtures live in the system temp folder; `scripts/build.py` is imported as a
module (with bytecode writes disabled, see test_binding_coverage.py), the
mobile env vars are stripped per test (a host's own exports must never decide
a guard), and REPO_ROOT is patched to the fixture — the in-tree
`vendor/kylinmask` link stays inert, so a local vendor can never turn a
missing-input guard into a false pass.

    python3 test/scripts/test_mobile_package.py
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import types
import unittest
import unittest.mock
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"
VERSION = "v0.1.0"

_JNI = "jni/arm64-v8a"
_WRAPPER_AAR_ENTRIES = (
    "AndroidManifest.xml",
    "classes.jar",
    _JNI + "/libkylin_ocr_jni.so",
    _JNI + "/libc++_shared.so",
)


def _load_build_module():
    """Import scripts/build.py as a module (it is a script, not a package).

    `sys.dont_write_bytecode` is forced for the duration so no
    `scripts/__pycache__/` lands in the repo tree (AGENTS.md "Runtime & Temp
    Files"); the same guard test_binding_coverage.py uses.
    """
    spec = importlib.util.spec_from_file_location("kylinocr_build_script_mobile",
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

# Toolchain env vars the two mobile paths consume. Module roots are injected
# through build.py's explicit resolver, so a host's own exports (ANDROID_NDK, …)
# must never bleed into a guard verdict: every build-side test strips these.
_MOBILE_ENV_KEYS = (
    "ONNXRUNTIME_LIBDIR", "ONNXRUNTIME_INCLUDE_DIR", "ONNXRUNTIME_OHOS_DIR",
    "ANDROID_NDK", "ANDROID_NDK_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT",
)


@contextlib.contextmanager
def _stripped_mobile_env(**values):
    """Remove the mobile env vars, optionally re-adding fixture values.

    Full restoration on exit: fixture-written keys that were not previously
    present are dropped again, previously present ones are put back.
    """
    saved = {key: os.environ.pop(key) for key in _MOBILE_ENV_KEYS
             if key in os.environ}
    try:
        for key, value in values.items():
            os.environ[key] = str(value)
        yield
    finally:
        for key in _MOBILE_ENV_KEYS:
            if key in saved:
                os.environ[key] = saved[key]
            else:
                os.environ.pop(key, None)


def _stub(name):
    return b"kylinocr-mobile-stub:" + name.encode("utf-8")


def _stub_wrapper_aar(path):
    """Write a minimal but REAL wrapper AAR: exactly the gradle entry set."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in _WRAPPER_AAR_ENTRIES:
            payload = b"manifest/classes stub" if not entry.endswith(".so") \
                else _stub(entry.rsplit("/", 1)[-1])
            zf.writestr(entry, payload)
    return path


def _fake_stage(root):
    """The four staged core libs (what the kotlin arm leaves in stage/lib)."""
    lib = root / "stage" / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    for module in ("cls", "det", "rec", "ocr"):
        (lib / ("libkylin_%s.so" % module)).write_bytes(_stub("kylin-" + module))
    return root


def _fake_ort_android(root):
    """onnxruntime-android root: headers/ + jni/arm64-v8a/libonnxruntime.so."""
    (root / "jni" / "arm64-v8a").mkdir(parents=True, exist_ok=True)
    (root / "jni" / "arm64-v8a" / "libonnxruntime.so").write_bytes(
        _stub("onnxruntime"))
    (root / "headers").mkdir(parents=True, exist_ok=True)
    (root / "headers" / "onnxruntime_cxx_api.h").write_text("stub\n")
    return root


def _fake_ort_ohos(root):
    """Primary OHOS layout: include/ + lib/libonnxruntime.so."""
    (root / "lib").mkdir(parents=True, exist_ok=True)
    (root / "lib" / "libonnxruntime.so").write_bytes(_stub("onnxruntime-ohos"))
    (root / "include").mkdir(parents=True, exist_ok=True)
    (root / "include" / "onnxruntime_cxx_api.h").write_text("stub\n")
    return root


def _fake_kylinmask_android(root):
    (root / "lib" / "android-arm64").mkdir(parents=True, exist_ok=True)
    (root / "lib" / "android-arm64" / "libkylinmask.so").write_bytes(
        _stub("kylinmask-android"))
    return root


def _fake_kylinmask_ohos(root):
    (root / "lib" / "ohos-arm64").mkdir(parents=True, exist_ok=True)
    (root / "lib" / "ohos-arm64" / "libkylinmask.so").write_bytes(
        _stub("kylinmask-ohos"))
    return root


def _fake_mobile_tiny_models(repo):
    """Minimal pinned tiny manifest + byte stubs for offline pack tests."""
    models = repo / "core" / "local" / "models"
    stages = {}
    for stage, filename in (
            ("det", "det.onnx"),
            ("rec", "rec.onnx"),
            ("dict", "ppocr_keys_v6.txt")):
        path = models / "v6" / "tiny" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = _stub("tiny-" + filename)
        path.write_bytes(payload)
        stages[stage] = {
            "filename": "v6/tiny/" + filename,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "bytes": len(payload),
        }
    manifest = {
        "plugins": {
            "ppocr-v6-tiny": {
                "platform_families": ["desktop", "mobile", "ios", "android", "ohos"],
                "mobile_bundle": {
                    "root": "models/v6/tiny",
                    "stages": ["det", "rec", "dict"],
                },
                "stages": stages,
            }
        }
    }
    (models / "models.manifest").write_text(
        json.dumps(manifest), encoding="utf-8")
    return models


class MobileFixtureMixin(unittest.TestCase):
    """Temp build root + fixture repo; build.py's repo root is NEVER the real one.

    `build._resolve_kylinmask_opt()` falls back to `<REPO_ROOT>/vendor/
    kylinmask`, and this host may have a populated vendor link — so every
    assembler test runs against a patched REPO_ROOT (the vendored dir stays
    inert) and strips the mobile env vars. The gradle module files are patched
    in only where a test is specifically about them (the HAR tree).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-mobile-pkg-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        patcher = unittest.mock.patch.object(build, "REPO_ROOT", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.tmp / "root"
        # fail() prints to stderr; keep the guard runs quiet by default.
        self._stdout = io.StringIO()
        self._stderr = io.StringIO()

    def _quiet(self):
        """One context manager holding BOTH redirects (fail() writes stderr)."""
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stdout(self._stdout))
        stack.enter_context(contextlib.redirect_stderr(self._stderr))
        return stack

    # -- kotlin (android-arm64) --

    def _aar_inputs(self):
        """Valid android packaging inputs; see the guard tests dropping pieces."""
        root = self.root
        _fake_mobile_tiny_models(self.repo)
        _stub_wrapper_aar(root / "binding" / "kotlin" / "wrapper.aar")
        _fake_stage(root)
        ort = _fake_ort_android(self.tmp / "ort-android")
        _fake_kylinmask_android(self.tmp / "kylinmask-android")
        return root, ort

    def _android_env(self, ort, *, without_ort=False, without_mask=False):
        values = {}
        if not without_ort:
            values["ONNXRUNTIME_LIBDIR"] = ort / "jni" / "arm64-v8a"
            values["ONNXRUNTIME_INCLUDE_DIR"] = ort / "headers"
        stack = contextlib.ExitStack()
        stack.enter_context(_stripped_mobile_env(**values))
        stack.enter_context(unittest.mock.patch.object(
            build, "KYLINMASK_ROOT_OVERRIDE",
            None if without_mask else self.tmp / "kylinmask-android"))
        return stack

    # -- arkts (ohos-arm64) --

    def _har_inputs(self):
        """Valid ohos packaging inputs; see the guard tests dropping pieces."""
        root = self.root
        _fake_mobile_tiny_models(self.repo)
        (root / "bin").mkdir(parents=True, exist_ok=True)
        for name in build.NAPI_MODULE_LIBS:
            (root / "bin" / name).write_bytes(_stub(name))
        _fake_ort_ohos(self.tmp / "ort-ohos")
        _fake_kylinmask_ohos(self.tmp / "kylinmask-ohos")
        module = self.repo / "core" / "native" / "ohos"
        module.mkdir(parents=True, exist_ok=True)
        for rel in ("oh-package.json5", "src/main/cpp/index.d.ts"):
            source = REPO_ROOT / "core" / "native" / "ohos" / rel
            target = module / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(source), str(target))
        return root

    def _ohos_env(self, *, without_ort=False, without_mask=False):
        values = {}
        if not without_ort:
            values["ONNXRUNTIME_OHOS_DIR"] = self.tmp / "ort-ohos"
        stack = contextlib.ExitStack()
        stack.enter_context(_stripped_mobile_env(**values))
        stack.enter_context(unittest.mock.patch.object(
            build, "KYLINMASK_ROOT_OVERRIDE",
            None if without_mask else self.tmp / "kylinmask-ohos"))
        # Byte stubs stand in for the pinned native slice; digest enforcement is
        # tested separately with the real contract pin.
        stack.enter_context(unittest.mock.patch.object(
            build.module_contract, "verify_expected_digest",
            return_value="fixture-digest"))
        return stack


class TestMobileTinyAssetStaging(MobileFixtureMixin):
    """The shared mobile tiny stage is pinned and fails closed on drift."""

    def test_stages_all_three_pinned_files(self):
        _fake_mobile_tiny_models(self.repo)
        staged = build.stage_mobile_tiny_assets(
            self.root, "assets/models/v6/tiny")
        self.assertEqual(staged, [
            "assets/models/v6/tiny/det.onnx",
            "assets/models/v6/tiny/rec.onnx",
            "assets/models/v6/tiny/ppocr_keys_v6.txt",
        ])
        for relative in staged:
            filename = Path(relative).name
            self.assertEqual((self.root / relative).read_bytes(),
                             _stub("tiny-" + filename))

    def test_drifted_pin_fails_closed(self):
        _fake_mobile_tiny_models(self.repo)
        models = self.repo / "core" / "local" / "models"
        (models / "v6" / "tiny" / "det.onnx").write_bytes(b"tampered")
        with self._quiet():
            with self.assertRaises(SystemExit):
                build.stage_mobile_tiny_assets(
                    self.root, "assets/models/v6/tiny")


class TestKotlinAarGuards(MobileFixtureMixin):
    """android-arm64 packaging fails closed on every missing input."""

    def test_missing_wrapper_aar_fails_closed(self):
        root, ort = self._aar_inputs()
        shutil.rmtree(root / "binding" / "kotlin")
        with self._android_env(ort), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)

    def test_incomplete_stage_fails_closed(self):
        # The byte stub proves nothing — the guard inspects the stage by NAME.
        root, ort = self._aar_inputs()
        for module in ("cls", "det", "rec"):
            (root / "stage" / "lib" / ("libkylin_%s.so" % module)).unlink()
        with self._android_env(ort), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)

    def test_missing_onnxruntime_android_fails_closed(self):
        # KylinMask present, ORT slice missing: the pack still aborts.
        root, ort = self._aar_inputs()
        shutil.rmtree(ort / "jni")
        with self._android_env(ort), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)

    def test_missing_kylinmask_android_fails_closed(self):
        root, ort = self._aar_inputs()
        with self._android_env(ort, without_mask=True), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)

    def test_missing_onnxruntime_env_fails_closed(self):
        # No LIBDIR/INCLUDE_DIR pair at all: the same abort, named by its env.
        root, ort = self._aar_inputs()
        with self._android_env(ort, without_ort=True), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)

    def test_duplicate_injected_names_are_deduped(self):
        # AGP's imported-shared-library packaging may copy core/ORT natives into
        # the wrapper AAR themselves (stripped copies). The pack owns the load
        # set: EVERY injected name appears exactly once, carrying the STAGED
        # source bytes — a duplicate jni/ entry would make loader resolution
        # undefined.
        root, ort = self._aar_inputs()
        with zipfile.ZipFile(str(root / "binding" / "kotlin" / "wrapper.aar"),
                             "a", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(_JNI + "/libkylin_cls.so", b"gradle-copied-stripped")
        with self._android_env(ort), self._quiet():
            build.assemble_kotlin_aar(root, "release", VERSION, False)
        aar = root / "pkg" / ("kylinocr-%s-kotlin-android-arm64.aar" % VERSION)
        with zipfile.ZipFile(str(aar), "r") as zf:
            names = zf.namelist()
            self.assertEqual(names.count(_JNI + "/libkylin_cls.so"), 1,
                             "the pack left a duplicate load-set entry")
            self.assertEqual(zf.read(_JNI + "/libkylin_cls.so"),
                             _stub("kylin-cls"),
                             "the staged source must win over the wrapper copy")

    def test_short_wrapper_aar_is_rejected(self):
        # The pack restages the gradle OUTPUT — it must never invent the JNI
        # bridge or the STL runtime it requires beside the core.
        root, ort = self._aar_inputs()
        with zipfile.ZipFile(str(root / "binding" / "kotlin" / "wrapper.aar"),
                             "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("AndroidManifest.xml", "manifest stub")
        with self._android_env(ort), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_kotlin_aar(root, "release", VERSION, False)


class TestKotlinAarAssembly(MobileFixtureMixin):
    """The happy path: one AAR, wrapper + core + deps, digest sidecar."""

    def test_assembles_the_documented_aar_shape(self):
        root, ort = self._aar_inputs()
        with self._android_env(ort), self._quiet():
            build.assemble_kotlin_aar(root, "release", VERSION, False)
        aar = root / "pkg" / ("kylinocr-%s-kotlin-android-arm64.aar" % VERSION)
        self.assertTrue(aar.is_file(), "the AAR was not staged in pkg/")
        sidecar = aar.with_name(aar.name + ".sha256")
        self.assertTrue(sidecar.is_file(), "the sha256 sidecar was not written")
        self.assertEqual(
            sidecar.read_text(encoding="utf-8").split()[0],
            hashlib.sha256(aar.read_bytes()).hexdigest(),
            "the sidecar digest does not match the AAR")

        match = build.ASSET_NAME_RE.match(aar.name)
        self.assertIsNotNone(match, "the asset name is not canonical")
        self.assertEqual(match.group("language"), "kotlin")
        self.assertEqual(match.group("platform"), "android-arm64")
        self.assertEqual(build.store_slot("kylinocr", "kotlin", "android-arm64"),
                         "kotlin-android-arm64")

        with zipfile.ZipFile(str(aar), "r") as zf:
            names = zf.namelist()
            natives = sorted(name for name in names if name.startswith(_JNI + "/"))
            # 2 from the wrapper (bridge + STL runtime) + 6 injected =
            # the full on-device load set. Anything else means the pack invented
            # (or dropped) a load-time dependency.
            self.assertEqual(natives, sorted([
                _JNI + "/libkylin_ocr_jni.so",
                _JNI + "/libc++_shared.so",
                _JNI + "/libkylin_cls.so",
                _JNI + "/libkylin_det.so",
                _JNI + "/libkylin_rec.so",
                _JNI + "/libkylin_ocr.so",
                _JNI + "/libonnxruntime.so",
                _JNI + "/libkylinmask.so",
            ]), "the AAR jniLibs are not the documented load set")
            self.assertIn("classes.jar", names)
            self.assertIn("AndroidManifest.xml", names)
            self.assertFalse(any(name.endswith(".sha256") for name in names),
                             "a digest sidecar must sit beside the asset, not in it")
            # The copy is REAL: an injected entry carries the SOURCE bytes.
            self.assertEqual(zf.read(_JNI + "/libkylin_cls.so"),
                             _stub("kylin-cls"))
            self.assertEqual(zf.read(_JNI + "/libonnxruntime.so"),
                             _stub("onnxruntime"))
            self.assertEqual(zf.read(_JNI + "/libkylinmask.so"),
                             _stub("kylinmask-android"))
            # The wrapper entries survive verbatim (classes payload untouched).
            self.assertEqual(zf.read("classes.jar"), b"manifest/classes stub")
            for filename in ("det.onnx", "rec.onnx", "ppocr_keys_v6.txt"):
                entry = "assets/models/v6/tiny/" + filename
                self.assertIn(entry, names,
                              "the AAR must bundle the pinned tiny model")
                self.assertEqual(zf.read(entry), _stub("tiny-" + filename))


class TestArktsHarGuards(MobileFixtureMixin):
    """ohos-arm64 packaging fails closed on every missing input."""

    def test_missing_napi_bridges_fails_closed(self):
        root = self._har_inputs()
        for name in build.NAPI_MODULE_LIBS[1:]:
            (root / "bin" / name).unlink()
        with self._ohos_env(), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)

    def test_missing_onnxruntime_ohos_env_fails_closed(self):
        root = self._har_inputs()
        with self._ohos_env(without_ort=True), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)

    def test_missing_onnxruntime_ohos_library_fails_closed(self):
        # The env points at the root, but the root carries no libonnxruntime.so
        # under any accepted layout: abort, never pack a half HAR.
        root = self._har_inputs()
        (self.tmp / "ort-ohos" / "lib" / "libonnxruntime.so").unlink()
        with self._ohos_env(), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)

    def test_tampered_onnxruntime_ohos_fails_closed(self):
        root = self._har_inputs()
        real_verify = build.module_contract.verify_expected_digest
        with self._ohos_env(), self._quiet():
            with unittest.mock.patch.object(
                    build.module_contract, "verify_expected_digest",
                    side_effect=real_verify):
                with self.assertRaises(SystemExit):
                    build.assemble_arkts_har(root, "release", VERSION, False)
        self.assertIn("digest mismatch", self._stderr.getvalue())

    def test_ohos_ort_root_verifies_the_pin(self):
        self._har_inputs()
        real_verify = build.module_contract.verify_expected_digest
        with self._ohos_env(), self._quiet():
            with unittest.mock.patch.object(
                    build.module_contract, "verify_expected_digest",
                    side_effect=real_verify):
                with self.assertRaises(SystemExit):
                    build.ohos_ort_root()
        self.assertIn("digest mismatch", self._stderr.getvalue())

    def _ort_root_with_two_layouts(self, first, second):
        root = self.tmp / "ort-ohos-multi"
        (root / "libs" / "arm64-v8a").mkdir(parents=True, exist_ok=True)
        (root / "lib").mkdir(parents=True, exist_ok=True)
        (root / "libs" / "arm64-v8a" / "libonnxruntime.so").write_bytes(first)
        (root / "lib" / "libonnxruntime.so").write_bytes(second)
        return root

    @staticmethod
    def _pinned_ort_module(digest):
        real_module_by_id = build.module_contract.module_by_id

        def pinned(module_id, path=None):
            item = real_module_by_id(module_id, path)
            if module_id == "onnxruntime":
                item = dict(item)
                item["expected_sha256"] = {
                    "ohos-arm64": {"libonnxruntime.so": digest}}
            return item

        return pinned

    def test_ohos_ort_prefers_the_same_candidate_as_cmake(self):
        payload = b"pinned"
        root = self._ort_root_with_two_layouts(payload, payload)
        with unittest.mock.patch.object(
                build.module_contract, "module_by_id",
                side_effect=self._pinned_ort_module(
                    hashlib.sha256(payload).hexdigest())):
            selected = build._verify_ohos_ort_digest(root)
        self.assertEqual(selected,
                         root / "libs" / "arm64-v8a" / "libonnxruntime.so")

    def test_tampered_cmake_first_candidate_fails_closed(self):
        root = self._ort_root_with_two_layouts(b"tampered", b"pinned")
        with _stripped_mobile_env(ONNXRUNTIME_OHOS_DIR=str(root)), self._quiet():
            with unittest.mock.patch.object(
                    build.module_contract, "module_by_id",
                    side_effect=self._pinned_ort_module(
                        hashlib.sha256(b"pinned").hexdigest())):
                with self.assertRaises(SystemExit):
                    build.ohos_ort_root()
        self.assertIn("digest mismatch", self._stderr.getvalue())

    def test_missing_kylinmask_ohos_fails_closed(self):
        root = self._har_inputs()
        with self._ohos_env(without_mask=True), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)

    def test_missing_har_manifest_fails_closed(self):
        root = self._har_inputs()
        (self.repo / "core" / "native" / "ohos" / "oh-package.json5").unlink()
        with self._ohos_env(), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)
        self.assertIn("oh-package.json5", self._stderr.getvalue(),
                      "the abort message must name the missing manifest")

    def test_missing_dts_fails_closed(self):
        root = self._har_inputs()
        (self.repo / "core" / "native" / "ohos"
         / "src" / "main" / "cpp" / "index.d.ts").unlink()
        with self._ohos_env(), self._quiet():
            with self.assertRaises(SystemExit):
                build.assemble_arkts_har(root, "release", VERSION, False)
        self.assertIn("index.d.ts", self._stderr.getvalue(),
                      "the abort message must name the missing declarations")


class TestArktsHarAssembly(MobileFixtureMixin):
    """The happy path: the HAR module tree + libs, version-rewritten, digest."""

    def test_assembles_the_documented_har_shape(self):
        root = self._har_inputs()
        with self._ohos_env(), self._quiet():
            build.assemble_arkts_har(root, "release", VERSION, False)
        har = root / "pkg" / ("kylinocr-%s-arkts-ohos-arm64.tar.gz" % VERSION)
        self.assertTrue(har.is_file(), "the HAR was not staged in pkg/")
        sidecar = har.with_name(har.name + ".sha256")
        self.assertTrue(sidecar.is_file(), "the sha256 sidecar was not written")
        self.assertEqual(
            sidecar.read_text(encoding="utf-8").split()[0],
            hashlib.sha256(har.read_bytes()).hexdigest(),
            "the sidecar digest does not match the HAR")

        match = build.ASSET_NAME_RE.match(har.name)
        self.assertIsNotNone(match, "the asset name is not canonical")
        self.assertEqual(match.group("language"), "arkts")
        self.assertEqual(match.group("platform"), "ohos-arm64")
        self.assertEqual(build.store_slot("kylinocr", "arkts", "ohos-arm64"),
                         "arkts-ohos-arm64")

        with tarfile.open(str(har)) as tf:
            members = tf.getnames()
            self.assertIn("oh-package.json5", members)
            self.assertIn("src/main/cpp/index.d.ts", members)
            for name in build.NAPI_MODULE_LIBS:
                self.assertIn("libs/arm64-v8a/" + name, members)
            self.assertIn("libs/arm64-v8a/libonnxruntime.so", members)
            self.assertIn("libs/arm64-v8a/libkylinmask.so", members)
            # A HAR carries no `.ets` facade: consumers import the NAPI modules
            # by name (declared in index.d.ts), exactly like the E2E sample.
            self.assertFalse([name for name in members if name.endswith(".ets")],
                             "the HAR must ship no .ets facade")
            # The pack version IS the release version (KylinMask pack_arkts
            # contract): the authored `0.0.0` placeholder is rewritten.
            packaged = tf.extractfile("oh-package.json5").read().decode("utf-8")
            self.assertIn('"version": "0.1.0"', packaged,
                          "the HAR version was not rewritten to the release version")
            self.assertNotIn('"version": "0.0.0"', packaged)
            # The copy is REAL: a bridge entry carries the SOURCE bytes.
            self.assertEqual(
                tf.extractfile("libs/arm64-v8a/libcls_napi.so").read(),
                _stub("libcls_napi.so"))
            for filename in ("det.onnx", "rec.onnx", "ppocr_keys_v6.txt"):
                entry = "src/main/resources/rawfile/models/v6/tiny/" + filename
                self.assertIn(entry, members,
                              "the HAR must bundle the pinned tiny rawfile")
                self.assertEqual(tf.extractfile(entry).read(),
                                 _stub("tiny-" + filename))


class TestBuilderBlockersAreRecorded(MobileFixtureMixin):
    """build-side: missing inputs → logged skip (lenient) / exit (--strict).

    These never invoke cmake/gradle: the blockers are detected BEFORE any
    toolchain call, which is precisely the contract (skip = explicit reason,
    never a fake pass). No mobile env is set at all — the same state a
    toolchain-less lane or a fresh host hits.
    """

    def _patch_toolchains_absent(self):
        original = build.shutil.which

        def which(name, *args, **kwargs):
            if name in ("gradle", "gradlew", "kotlinc", "cmake"):
                return None
            return original(name, *args, **kwargs)

        patcher = unittest.mock.patch.object(build.shutil, "which", which)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _assert_skip_then_fatal(self, call, lang, markers):
        """The lenient tier records WHY; --strict turns once into a hard exit."""
        with _stripped_mobile_env(), self._quiet():
            call(False)
        out = self._stdout.getvalue()
        for marker in ["skip [%s]" % lang] + markers:
            self.assertIn(marker, out,
                          "the skip line must name its blocker: %s (got %r)"
                          % (marker, out))
        self._stdout.seek(0)
        self._stdout.truncate()
        with _stripped_mobile_env(), self._quiet():
            with self.assertRaises(SystemExit):
                call(True)

    def test_kotlin_builder_records_blockers(self):
        self._patch_toolchains_absent()
        self._assert_skip_then_fatal(
            lambda strict: build.build_kotlin_wrapper_aar(self.root, strict),
            "kotlin",
            ["gradle", "ANDROID_NDK", "Android SDK",
             "staged core", "onnxruntime-android", "KylinMask"])

    def test_arkts_builder_records_blockers(self):
        self._patch_toolchains_absent()
        self._assert_skip_then_fatal(
            lambda strict: build.build_ohos_napi_bridges(self.root, strict),
            "arkts",
            ["cmake", "OHOS", "ONNXRUNTIME", "KylinMask"])


class TestMobileAssetStaged(MobileFixtureMixin):
    """`package` wraps the mobile binding only when THIS build staged it.

    A core-only package (the CI validation lanes and the documented
    `package --platform android-arm64|ohos-arm64` flow) must not fail, while a
    partial ArkTS bridge set must still reach the assembler's fail-closed check.
    """

    def test_core_only_root_is_not_staged(self):
        self.assertFalse(build.mobile_asset_staged("android-arm64", self.root))
        self.assertFalse(build.mobile_asset_staged("ohos-arm64", self.root))

    def test_kotlin_wrapper_aar_is_the_android_marker(self):
        _stub_wrapper_aar(self.root / "binding" / "kotlin" / "wrapper.aar")
        self.assertTrue(build.mobile_asset_staged("android-arm64", self.root))
        self.assertFalse(build.mobile_asset_staged("ohos-arm64", self.root))

    def test_any_napi_bridge_is_the_arkts_marker(self):
        (self.root / "bin").mkdir(parents=True)
        (self.root / "bin" / build.NAPI_MODULE_LIBS[0]).write_bytes(_stub("arm64"))
        self.assertTrue(build.mobile_asset_staged("ohos-arm64", self.root))
        self.assertFalse(build.mobile_asset_staged("android-arm64", self.root))

    def test_other_platforms_are_never_staged(self):
        self.assertFalse(build.mobile_asset_staged("darwin-arm64", self.root))

    # -- cmd_package wiring: the predicate must actually gate the assemblers --

    def _package_args(self, platform):
        return types.SimpleNamespace(platform=platform, config="release",
                                     version=VERSION, allow_cross=True, strict=False)

    def _package_patches(self, platform, **assemblers):
        stack = contextlib.ExitStack()
        for name, value in (("check_binding_coverage", unittest.mock.DEFAULT),
                            ("resolve_platform", platform),
                            ("resolve_version", VERSION),
                            ("ensure_layout", self.root)):
            if name == "check_binding_coverage":
                stack.enter_context(unittest.mock.patch.object(build, name))
            else:
                stack.enter_context(unittest.mock.patch.object(build, name,
                                                               return_value=value))
        stack.enter_context(unittest.mock.patch.object(build, "DIST_ROOT",
                                                       self.tmp / "dist"))
        for name, value in assemblers.items():
            stack.enter_context(unittest.mock.patch.object(build, name, **value))
        return stack

    def test_core_only_package_skips_the_assemblers(self):
        # One context per platform: resolve_platform is pinned to the platform
        # under test, so a single shared patch would re-run android for both.
        for platform in ("android-arm64", "ohos-arm64"):
            with self._package_patches(
                    platform,
                    assemble_kotlin_aar={"side_effect": AssertionError("kotlin assembler ran")},
                    assemble_arkts_har={"side_effect": AssertionError("arkts assembler ran")}):
                with self._quiet():
                    self.assertEqual(build.cmd_package(self._package_args(platform)), 0)

    def test_staged_binding_reaches_the_assembler(self):
        _stub_wrapper_aar(self.root / "binding" / "kotlin" / "wrapper.aar")
        with self._package_patches("android-arm64") as stack:
            assembler = stack.enter_context(
                unittest.mock.patch.object(build, "assemble_kotlin_aar"))
            with self._quiet():
                self.assertEqual(build.cmd_package(self._package_args("android-arm64")), 0)
        assembler.assert_called_once()


class TestMobileLangsArePlatformBound(unittest.TestCase):
    """`select_langs` filters the mobile langs BEFORE probing their toolchains.

    A default `--lang all --strict` build on a host without gradle/OHOS must stay
    green; only an EXPLICIT selection on the wrong target is an error.
    """

    ALL_EXEMPT = frozenset(build.LANGS)

    def test_default_all_excludes_the_other_targets_mobile_langs(self):
        for platform_slug in ("darwin-arm64", "android-arm64", "ohos-arm64"):
            langs = build.select_langs("all", strict=True, exempt=self.ALL_EXEMPT,
                                       platform_slug=platform_slug)
            self.assertEqual("kotlin" in langs, platform_slug == "android-arm64")
            self.assertEqual("arkts" in langs, platform_slug == "ohos-arm64")

    def test_explicit_wrong_target_is_fatal_under_strict(self):
        with self.assertRaises(SystemExit):
            build.select_langs("kotlin", strict=True, platform_slug="ohos-arm64")
        with self.assertRaises(SystemExit):
            build.select_langs("arkts", strict=True, platform_slug="android-arm64")

    def test_explicit_right_target_keeps_the_lang(self):
        self.assertIn("kotlin", build.select_langs(
            "kotlin", strict=True, exempt={"kotlin"}, platform_slug="android-arm64"))
        self.assertIn("arkts", build.select_langs(
            "arkts", strict=True, exempt={"arkts"}, platform_slug="ohos-arm64"))


class TestMobileDeclarationContract(unittest.TestCase):
    """The declared slots/probes match the shipped wrapper + module trees."""

    def test_mobile_slots_are_expected_and_not_blocked(self):
        for slot in ("kotlin-android-arm64", "arkts-ohos-arm64"):
            self.assertIn(slot, build.EXPECTED_RELEASE_SLOTS,
                          "%s must be part of a complete release" % slot)
            self.assertNotIn(slot, build.BLOCKED_RELEASE_SLOTS,
                             "%s is genuinely producible — never blocked" % slot)

    def test_langs_and_probes(self):
        self.assertIn("kotlin", build.LANGS)
        self.assertIn("arkts", build.LANGS)
        # The arkts deliverable is a direct CMake NAPI build — hvigor/ohpm are
        # the DEVICE sample's tools and must not gate the packaging arm.
        self.assertEqual(build.LANG_TOOL_PROBES["arkts"], ("cmake",))
        self.assertIn("gradle", build.LANG_TOOL_PROBES["kotlin"])
        self.assertEqual(build.BINDING_DIR_LANGS.get("wrappers/kotlin"),
                         ("kotlin", "build.gradle"))

    def test_wrapper_module_declares_the_shared_stl(self):
        # The staged core is built with -DANDROID_STL=c++_shared (build.py): the
        # bridge must use the SAME STL, or the AAR embeds two libc++ variants
        # (two runtimes to load, and an ABI mismatch waiting for one of them to
        # load first). The AAR pack asserts the libc++_shared entry — only this
        # flag produces it from the gradle externalNativeBuild.
        gradle = (REPO_ROOT / "wrappers" / "kotlin" / "build.gradle").read_text(
            encoding="utf-8")
        self.assertIn("-DANDROID_STL=c++_shared", gradle)

    def test_har_module_tree_is_facadeless_napi(self):
        module = REPO_ROOT / "core" / "native" / "ohos"
        manifest = (module / "oh-package.json5").read_text(encoding="utf-8")
        self.assertIn('"name": "@kylinlab/kylinocr"', manifest)
        self.assertIn('"main": ""', manifest,
                      "the HAR ships no .ets facade — main must be empty")
        self.assertTrue(re.search(r'"version"\s*:\s*"0\.0\.0"', manifest),
                        "the authored manifest carries the pack-time placeholder")
        self.assertIn("LicenseRef-Proprietary", manifest)
        declarations = (module / "src" / "main" / "cpp" / "index.d.ts").read_text(
            encoding="utf-8")
        for name in build.NAPI_MODULE_LIBS:
            self.assertIn(name, declarations,
                          "index.d.ts must declare the %s import" % name)

    def test_napi_target_names(self):
        # The sample imports `libcls_napi.so` — no `kylin_` prefix. Renaming a
        # bridge here would orphan every consumer of the HAR.
        self.assertEqual(
            build.NAPI_MODULE_LIBS,
            ("libcls_napi.so", "libdet_napi.so", "librec_napi.so", "libocr_napi.so"))
        self.assertEqual(
            build.KOTLIN_STAGED_NATIVES,
            ("libkylin_cls.so", "libkylin_det.so", "libkylin_rec.so",
             "libkylin_ocr.so", "libonnxruntime.so", "libkylinmask.so"))


class TestKylinmaskSliceScoping(unittest.TestCase):
    """A platform-addressed KylinMask package must yield the TARGET's slice.

    Regression: the core CMake globs `${KYLINMASK_ROOT}/lib/*`, so handing it the
    multi-slice vendor root let find_library resolve whichever slug listed
    first — on this host it linked `lib/android-arm64/libkylinmask.so` into the
    darwin-x64 core and ld rejected it ("unknown file type"). The scope helper
    must therefore copy the requested slice for host-native targets too, not
    only for MOBILE_SLUGS.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-km-scope-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        patcher = unittest.mock.patch.object(build, "BUILD_ROOT", self.tmp / "build")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.km = self.tmp / "kylinmask"
        for slug in build.MOBILE_SLUGS + ("darwin-x64", "linux-x64"):
            lib = self.km / "lib" / slug
            lib.mkdir(parents=True)
            (lib / "libkylinmask.so").write_bytes(_stub(slug))
        (self.km / "include").mkdir()
        (self.km / "include" / "kylinmask.hpp").write_text("stub\n")

    def test_host_native_target_gets_only_its_slice(self):
        scoped = build.cpp_scope_kylinmask("darwin-x64", self.km)
        self.assertNotEqual(scoped, self.km, "host-native must be scoped too")
        self.assertTrue((scoped / "lib" / "darwin-x64" / "libkylinmask.so").is_file())
        self.assertFalse((scoped / "lib" / "android-arm64").exists(),
                         "a sibling slug must never reach the core CMake glob")
        self.assertTrue((scoped / "include" / "kylinmask.hpp").is_file())

    def test_mobile_target_still_gets_its_slice(self):
        scoped = build.cpp_scope_kylinmask("ios-arm64", self.km)
        self.assertTrue((scoped / "lib" / "ios-arm64" / "libkylinmask.so").is_file())
        self.assertFalse((scoped / "lib" / "android-arm64").exists())

    def test_flat_legacy_package_is_used_as_is(self):
        flat = self.tmp / "flat-kylinmask"
        (flat / "lib").mkdir(parents=True)
        (flat / "lib" / "libkylinmask.dylib").write_bytes(_stub("flat"))
        (flat / "include").mkdir()
        self.assertEqual(build.cpp_scope_kylinmask("darwin-x64", flat), flat)

    def test_windows_import_library_name_is_staged(self):
        win = self.tmp / "win-kylinmask"
        (win / "lib" / "windows-x64").mkdir(parents=True)
        (win / "lib" / "windows-x64" / "kylinmask.lib").write_bytes(_stub("win"))
        scoped = build.cpp_scope_kylinmask("windows-x64", win)
        self.assertTrue((scoped / "lib" / "windows-x64" / "kylinmask.lib").is_file())

    def test_windows_runtime_dll_and_aux_lib_are_staged(self):
        win = self.tmp / "win-kylinmask-runtime"
        lib = win / "lib" / "windows-x64"
        lib.mkdir(parents=True)
        for name in ("kylinmask.lib", "kylinmask.dll", "kylinmask.dll.lib"):
            (lib / name).write_bytes(_stub(name))
        scoped = build.cpp_scope_kylinmask("windows-x64", win)
        for name in ("kylinmask.lib", "kylinmask.dll", "kylinmask.dll.lib"):
            self.assertTrue((scoped / "lib" / "windows-x64" / name).is_file(),
                            "windows KylinMask slice dropped %s" % name)

    def test_stage_modules_finds_scoped_windows_kylinmask_dll(self):
        win = self.tmp / "win-kylinmask-stage"
        lib = win / "lib" / "windows-x64"
        lib.mkdir(parents=True)
        for name in ("kylinmask.lib", "kylinmask.dll", "kylinmask.dll.lib"):
            (lib / name).write_bytes(_stub(name))
        scoped = build.cpp_scope_kylinmask("windows-x64", win)
        ocr_bin = self.tmp / "ocr-bin"
        ocr_bin.mkdir()
        (ocr_bin / "kylin_ocr.dll").write_bytes(_stub("kylin_ocr.dll"))
        stage_root = self.tmp / "stage"
        build.module_contract.stage_modules(
            stage_root, "windows-x64", ocr_bin, scoped, onnx_libdir=None)
        bundle = stage_root / "lib"
        self.assertTrue((bundle / "kylinmask.dll").is_file())
        self.assertTrue((bundle / "kylinmask.dll.lib").is_file())
        self.assertTrue((bundle / "kylin_ocr.dll").is_file())

    def test_slice_without_a_library_fails_closed(self):
        empty = self.tmp / "empty-kylinmask"
        (empty / "lib" / "darwin-x64").mkdir(parents=True)
        (empty / "include").mkdir()
        with self.assertRaises(SystemExit):
            build.cpp_scope_kylinmask("darwin-x64", empty)

    def test_auxiliary_lib_subdir_is_not_platform_addressed(self):
        flat = self.tmp / "flat-with-cmake"
        (flat / "lib" / "cmake").mkdir(parents=True)
        (flat / "lib" / "libkylinmask.dylib").write_bytes(_stub("flat"))
        self.assertFalse(build._km_is_addressed(flat))

    def test_dry_run_returns_none_without_touching_disk(self):
        with unittest.mock.patch.object(build, "DRY_RUN", True):
            self.assertIsNone(build.cpp_scope_kylinmask("darwin-x64", self.km))
        self.assertFalse((self.tmp / "build" / "kylinmask-staging").exists())


if __name__ == "__main__":
    unittest.main()
