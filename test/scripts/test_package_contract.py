#!/usr/bin/env python3
"""Package-contract checks (TODO-012).

Three rules are asserted here because prose alone let them drift:

1. A core slice extracts into `lib/<os>-<arch>/` — never a flat `lib/` — and
   carries the package root documents (PackageConfig §6.1 item 5 / §6.2).
2. `core/local/models` has exactly ONE owner, the `-data-any` package
   (`models/` + `manifest.json` + `checksums.txt`, §6.3 `data` row), so one
   release does not ship the same weights once per language.
3. `<product>.json` evolves ADDITIVELY: a producer that adds a field must not
   break the consumer, which is verified against the real published-artifact
   reader in `test/e2e/run_e2e.py` rather than a stand-in.

Plus the 2 GB single-asset ceiling (§6.1 item 6), exercised with an injected
limit so the test does not need a real 2 GB file.
"""

import hashlib
import importlib.util
import json
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"
E2E_DIR = REPO_ROOT / "test" / "e2e"
VERSION = "v0.1.0"
SLUG = "darwin-arm64"


def _load(path, name):
    """Import a module by path without leaving a `__pycache__` in the repo."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build = _load(BUILD_SCRIPT, "kylinocr_build_script_package_contract")
if str(E2E_DIR) not in sys.path:
    sys.path.insert(0, str(E2E_DIR))
e2e = _load(E2E_DIR / "run_e2e.py", "kylinocr_e2e_harness_package_contract")


def _fake_stage(root):
    """A minimal CMake-install-shaped stage: flat `lib/` + `include/`."""
    stage = root / "stage"
    (stage / "lib").mkdir(parents=True)
    (stage / "lib" / "libkylin_ocr.dylib").write_bytes(b"fake-core")
    (stage / "lib" / "libonnxruntime.dylib").write_bytes(b"fake-ort")
    headers = stage / "include" / "kylin" / "ocr"
    headers.mkdir(parents=True)
    (headers / "kylin_ocr.h").write_text("/* public api */\n", encoding="utf-8")
    return stage


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _extract(archive, destination):
    with tarfile.open(archive) as tf:
        try:
            tf.extractall(str(destination), filter="data")
        except TypeError:  # Python without the extraction filter
            tf.extractall(str(destination))


def _repack(source_archive, destination_archive, transform=None):
    work = Path(tempfile.mkdtemp(prefix="kylinocr-repack-"))
    try:
        _extract(source_archive, work)
        if transform is not None:
            transform(work)
        with tarfile.open(str(destination_archive), "w:gz") as tf:
            for item in sorted(work.iterdir()):
                tf.add(str(item), arcname=item.name, recursive=True)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


class CoreSliceLayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylinocr-pkg-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.root = self.tmp / "root"
        (self.root / "pkg").mkdir(parents=True)
        self.archive = build.package_core_slice(
            _fake_stage(self.root), self.root, SLUG, VERSION)
        with tarfile.open(self.archive) as tf:
            self.members = tf.getnames()
            self.directories = {member.name for member in tf.getmembers()
                                if member.isdir()}
            self.metadata = json.loads(
                tf.extractfile("kylinocr.json").read().decode("utf-8"))

    def test_libraries_live_under_the_store_slug(self):
        self.assertIn("lib/darwin-arm64/libkylin_ocr.dylib", self.members)
        self.assertIn("lib/darwin-arm64/libonnxruntime.dylib", self.members)
        self.assertNotIn("lib/libkylin_ocr.dylib", self.members,
                         "the slice shipped a FLAT lib/ (PackageConfig §6.2 forbids it)")

    def test_headers_and_root_documents_are_platform_independent(self):
        self.assertIn("include/kylin/ocr/kylin_ocr.h", self.members)
        for name in ("LICENSE", "README.md", "kylinocr.json"):
            self.assertIn(name, self.members,
                          "package root document %s is missing" % name)

    def test_metadata_lists_exactly_the_archived_files(self):
        listed = {entry["path"] for entry in self.metadata["files"]}
        archived = {name for name in self.members
                    if name not in self.directories and name != "kylinocr.json"}
        self.assertEqual(listed, archived,
                         "the sha256 list and the archive members disagree")
        self.assertEqual(self.metadata["platforms"], [SLUG])
        self.assertEqual(self.metadata["runtime"]["name"], build.RUNTIME_NAME)

    def test_the_published_artifact_reader_accepts_the_slice(self):
        info, error = e2e._resolve_published(
            self.archive, _sha256(self.archive), VERSION)
        self.assertIsNone(error, "the C15 reader rejected a valid slice: %s" % error)
        # Compare path PARTS, not a "/"-joined suffix: the reader returns a native
        # path, so the same store slug arrives with "\\" separators on Windows.
        self.assertEqual(Path(info["lib_dir"]).parts[-2:], ("lib", SLUG),
                         "the reader resolved %r instead of the store slug"
                         % info["lib_dir"])


class AdditiveMetadataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylinocr-additive-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.root = self.tmp / "root"
        (self.root / "pkg").mkdir(parents=True)
        self.archive = build.package_core_slice(
            _fake_stage(self.root), self.root, SLUG, VERSION)

    def test_a_new_producer_field_does_not_break_the_consumer(self):
        """A future `<product>.json` field must be ignored, not required."""
        def add_unknown_field(work):
            meta_path = work / "kylinocr.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["future"] = {"field": "added by a later producer"}
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

        extended = self.tmp / "extended.tar.gz"
        _repack(self.archive, extended, add_unknown_field)
        info, error = e2e._resolve_published(extended, _sha256(extended), VERSION)
        self.assertIsNone(error, "an additive field broke the consumer: %s" % error)
        self.assertEqual(info["version"], VERSION)
        self.assertNotIn("future", info,
                         "the consumer started surfacing an unknown field")


class DataPackageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylinocr-data-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.root = self.tmp / "root"
        (self.root / "pkg").mkdir(parents=True)
        self.models = self.tmp / "models"
        (self.models / "det").mkdir(parents=True)
        (self.models / "det" / "det.onnx").write_bytes(b"det-weights")
        (self.models / "rec.onnx").write_bytes(b"rec-weights")
        self.archive = build.assemble_data_package(
            self.root, VERSION, models_src=self.models)

    def test_asset_uses_the_data_language_slot(self):
        self.assertEqual(self.archive.name, "kylinocr-%s-data-any.tar.gz" % VERSION)

    def test_payload_is_models_plus_the_data_manifest(self):
        with tarfile.open(self.archive) as tf:
            members = set(tf.getnames())
        self.assertIn("models/rec.onnx", members)
        self.assertIn("models/det/det.onnx", members)
        self.assertIn("manifest.json", members)
        self.assertIn("checksums.txt", members)
        self.assertNotIn("kylinocr.json", members,
                         "a `data` package uses manifest.json, not <product>.json")

    def test_manifest_and_checksums_describe_the_shipped_models(self):
        extracted = self.tmp / "extracted"
        _extract(self.archive, extracted)
        manifest = json.loads(
            (extracted / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["kind"], "data")
        self.assertEqual(manifest["version"], VERSION)
        listed = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
        self.assertEqual(listed, {
            "models/rec.onnx": _sha256(extracted / "models" / "rec.onnx"),
            "models/det/det.onnx": _sha256(extracted / "models" / "det" / "det.onnx"),
        })
        checksums = {}
        for line in (extracted / "checksums.txt").read_text(
                encoding="utf-8").splitlines():
            digest, relative = line.split("  ", 1)
            checksums[relative] = digest
        self.assertEqual(checksums, listed,
                         "checksums.txt and manifest.json disagree")

    def test_models_have_exactly_one_owner_in_the_build_script(self):
        """No language assembler may stage models again (single-owner rule)."""
        source = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("def assemble_data_package(", source,
                      "the single-owner `-data-any` assembler is missing")
        self.assertNotIn('"assets" / "models"', source,
                         "a language assembler stages models into its own package "
                         "again — the model payload must have exactly ONE owner")
        self.assertEqual(
            source.count('shutil.copytree(str(models_src)'), 1,
            "`core/local/models` is copied by more than the data-package assembler")


class SingleAssetSizeGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylinocr-size-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def test_an_asset_over_the_ceiling_is_refused(self):
        asset = self.tmp / "too-big.tar.gz"
        asset.write_bytes(b"x" * 2048)
        with self.assertRaises(SystemExit):
            build.assert_asset_size(asset, limit=1024)

    def test_an_asset_at_the_ceiling_passes(self):
        asset = self.tmp / "at-the-limit.tar.gz"
        asset.write_bytes(b"x" * 1024)
        build.assert_asset_size(asset, limit=1024)


if __name__ == "__main__":
    unittest.main()
