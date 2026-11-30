#!/usr/bin/env python3
"""Contract, digest and conformance tests for the native model plugin seam.

The plugin seam must not change the C ABI or the consumer recognition call,
must keep the v4 baseline and all three v6 tiers pinned to tracked assets, and
must keep the example plugin as SKIP-with-reason.

    python3 test/scripts/test_native_model_plugins.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
MODELS = SDK_ROOT / "core" / "local" / "models"
MANIFEST = MODELS / "models.manifest"
DART_ROOT = SDK_ROOT / "wrappers" / "dart" / "lib" / "src"

CONF_PATH = SDK_ROOT / "test" / "runners" / "conformance.py"
SPEC = importlib.util.spec_from_file_location("conformance", CONF_PATH)
CONF = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = CONF
SPEC.loader.exec_module(CONF)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ManifestContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with MANIFEST.open(encoding="utf-8") as handle:
            cls.payload = json.load(handle)

    def test_v4_pins_match_the_tracked_assets(self) -> None:
        stages = self.payload["plugins"]["ppocr-v4"]["stages"]
        self.assertEqual(set(stages), {"det", "rec", "cls", "dict"})
        for stage, pin in stages.items():
            asset = MODELS / pin["filename"]
            self.assertTrue(asset.is_file(), f"missing pinned asset {asset}")
            self.assertEqual(sha256(asset), pin["sha256"], f"{stage} digest drift")
            self.assertEqual(asset.stat().st_size, pin["bytes"], f"{stage} size drift")

    def test_new_v6_tiers_are_pinned_to_official_assets(self) -> None:
        tiers = self.payload["plugins"]
        golden = json.loads((SDK_ROOT / "test" / "runners" / "golden.json")
                            .read_text(encoding="utf-8"))
        cases = (
            ("ppocr-v6-tiny", "v6Tiny", "v6/tiny", 6904, 6906, 0.4, 6270385),
            ("ppocr-v6-medium", "v6Medium", "v6/medium", 18708, 18710, 0.45, 138662763),
        )
        for plugin_id, tier, prefix, char_count, classes, box_thresh, payload in cases:
            entry = tiers[plugin_id]
            self.assertEqual(entry["tier"], tier)
            self.assertEqual(entry["status"], "available")
            self.assertEqual(entry["constants_status"],
                             "verified-against-official-config")
            if plugin_id == "ppocr-v6-tiny":
                self.assertEqual(entry["platform_families"], [
                    "desktop", "mobile", "ios", "android", "ohos"])
                self.assertEqual(entry["mobile_bundle"], {
                    "root": "models/v6/tiny",
                    "stages": ["det", "rec", "dict"],
                    "payload_bytes": payload,
                })
            else:
                self.assertEqual(entry["platform_families"], ["desktop"])
            self.assertEqual(entry["capabilities"]["orientationModes"], [])
            self.assertEqual(entry["source"]["license"], "apache-2.0")
            self.assertEqual(entry["dictionary"], "ppocr_keys_v6.txt")
            self.assertEqual(entry["char_count"], char_count)
            self.assertEqual(entry["payload_bytes"], payload)
            for stage, pin in entry["stages"].items():
                asset = MODELS / pin["filename"]
                self.assertTrue(asset.is_file(), f"missing {plugin_id} {stage}")
                self.assertEqual(sha256(asset), pin["sha256"],
                                 f"{plugin_id} {stage} digest drift")
                self.assertEqual(asset.stat().st_size, pin["bytes"],
                                 f"{plugin_id} {stage} size drift")
                self.assertTrue(pin["filename"].startswith(prefix))
            profile = self.payload["profiles"][tier]
            self.assertEqual(profile["status"], "ready")
            for stage in ("det", "rec", "dict"):
                self.assertEqual(profile[stage], entry["stages"][stage]["filename"])
                self.assertTrue((MODELS / profile[stage]).is_file())
            dict_text = (MODELS / f"{prefix}/ppocr_keys_v6.txt").read_text(
                encoding="utf-8")
            self.assertEqual(len(dict_text.splitlines()), char_count)
            self.assertTrue(golden["localAi"][plugin_id],
                            f"{plugin_id} needs a conformance golden")
            v6 = (DART_ROOT / "model_profiles" / "v6_desktop.dart").read_text(
                encoding="utf-8")
            self.assertIn("'rec.classes': %d" % classes, v6)
            self.assertIn("'det.boxThresh': %s" % box_thresh, v6)

    def test_v6_small_pins_match_the_official_assets(self) -> None:
        entry = self.payload["plugins"]["ppocr-v6-small"]
        self.assertEqual(entry["status"], "available")
        self.assertEqual(entry["constants_status"],
                         "verified-against-official-config")
        self.assertEqual(entry["platform_families"], ["desktop"])
        self.assertEqual(entry["capabilities"]["orientationModes"], [])
        self.assertEqual(entry["char_count"], 18708)
        self.assertEqual(entry["source"]["license"], "apache-2.0")
        for stage, pin in entry["stages"].items():
            asset = MODELS / pin["filename"]
            self.assertTrue(asset.is_file(), f"missing v6 asset {asset}")
            self.assertEqual(sha256(asset), pin["sha256"], f"v6 {stage} digest drift")
            self.assertEqual(asset.stat().st_size, pin["bytes"],
                             f"v6 {stage} size drift")
        profile = self.payload["profiles"]["v6Small"]
        self.assertEqual(profile["status"], "ready")
        for stage in ("det", "rec", "dict"):
            self.assertTrue((MODELS / profile[stage]).is_file())
        dict_text = (MODELS / "v6/small/ppocr_keys_v6.txt").read_text(
            encoding="utf-8")
        self.assertEqual(len(dict_text.splitlines()), 18708)
        golden = json.loads((SDK_ROOT / "test" / "runners" / "golden.json")
                            .read_text(encoding="utf-8"))
        self.assertTrue(golden["localAi"]["ppocr-v6-small"],
                        "ppocr-v6-small needs a provisioned conformance golden")

    def test_selection_is_build_time_only(self) -> None:
        selection = self.payload["selection"]
        self.assertFalse(selection["runtime_switching"])
        self.assertEqual(selection["key"], "KYLIN_NATIVE_MODEL_PLUGIN")
        self.assertEqual(selection["default"], "ppocr-v4")
        self.assertEqual(selection["registered_plugins"], [
            "ppocr-v4", "ppocr-v6-tiny", "ppocr-v6-small",
            "ppocr-v6-medium", "example-non-ppocr",
        ])

    def test_example_plugin_fabricates_nothing(self) -> None:
        entry = self.payload["plugins"]["example-non-ppocr"]
        self.assertEqual(entry["status"], "example-only")
        self.assertEqual(entry["stages"], {})
        self.assertIn(
            "SKIP-with-reason",
            self.payload["profiles"]["example-non-ppocr"]["reason"])
        capabilities = entry["capabilities"]
        for key in ("hasBbox", "hasConfidence", "hasReadingOrder",
                    "supportsTables", "supportsPdf"):
            self.assertFalse(capabilities[key])
        self.assertEqual(capabilities["orientationModes"], [])

    def test_dart_descriptors_match_the_manifest(self) -> None:
        contract = (DART_ROOT / "model_profile.dart").read_text(encoding="utf-8")
        v4 = (DART_ROOT / "model_profiles" / "v4_baseline.dart").read_text(
            encoding="utf-8")
        v6 = (DART_ROOT / "model_profiles" / "v6_desktop.dart").read_text(
            encoding="utf-8")
        example = (DART_ROOT / "model_profiles" / "example_plugin.dart").read_text(
            encoding="utf-8")
        self.assertIn("KYLIN_NATIVE_MODEL_PLUGIN", contract)
        self.assertIn("defaultPluginId = 'ppocr-v4'", contract)
        for pin in self.payload["plugins"]["ppocr-v4"]["stages"].values():
            self.assertIn(pin["sha256"], v4)
        for plugin_id in ("ppocr-v6-tiny", "ppocr-v6-small", "ppocr-v6-medium"):
            for pin in self.payload["plugins"][plugin_id]["stages"].values():
                self.assertIn(pin["sha256"], v6)
            self.assertIn(plugin_id, v6)
        self.assertIn("example-non-ppocr", example)
        self.assertNotIn("kylin_ocr_recognize", v4 + v6 + example)

    def test_v4_constants_match_the_native_core(self) -> None:
        det = (SDK_ROOT / "core" / "local" / "OCR" / "PaddleOCR" / "det"
               / "src" / "kylin_det.cpp").read_text(encoding="utf-8")
        rec = (SDK_ROOT / "core" / "local" / "OCR" / "PaddleOCR" / "rec"
               / "src" / "kylin_rec.cpp").read_text(encoding="utf-8")
        cls = (SDK_ROOT / "core" / "local" / "RotationDetect" / "PaddleDetect"
               / "cls" / "src" / "kylin_cls.cpp").read_text(encoding="utf-8")
        self.assertIsNotNone(re.search(r"DET_THRESHOLD\s*=\s*0\.3f", det))
        self.assertIsNotNone(re.search(r"DET_MAX_SIDE\s*=\s*960", det))
        self.assertIsNotNone(re.search(r"DET_MIN_AREA\s*=\s*16", det))
        self.assertIsNotNone(re.search(r"DET_UNCLIP_RATIO\s*=\s*1\.6f", det))
        self.assertIsNotNone(re.search(r"DET_BOX_MIN_SCORE\s*=\s*0\.5f", det))
        self.assertIsNotNone(re.search(r"REC_HEIGHT\s*=\s*48", rec))
        self.assertIsNotNone(re.search(r"REC_MAX_WIDTH\s*=\s*1600", rec))
        self.assertIsNotNone(re.search(r"CLS_HEIGHT\s*=\s*48", cls))
        self.assertIsNotNone(re.search(r"CLS_WIDTH\s*=\s*192", cls))
        v4 = (DART_ROOT / "model_profiles" / "v4_baseline.dart").read_text(
            encoding="utf-8")
        self.assertIn("'det.threshold': 0.3", v4)
        self.assertIn("'rec.maxWidth': 1600", v4)
        self.assertIn("'cls.width': 192", v4)


class ConformanceLaneTests(unittest.TestCase):
    def test_provisioned_tiers_are_probeable_and_example_stays_skip(self) -> None:
        with MANIFEST.open(encoding="utf-8") as handle:
            manifest = json.load(handle)
        with tempfile.TemporaryDirectory(prefix="kylinocr-plugins-") as tmp:
            root = Path(tmp)
            shutil.copy2(MANIFEST, root / "models.manifest")
            (root / "kylin_ocr.dll").write_bytes(b"probe-only")
            for plugin in manifest["plugins"].values():
                for pin in plugin.get("stages", {}).values():
                    filename = pin.get("filename")
                    if not filename:
                        continue
                    asset = root / filename
                    asset.parent.mkdir(parents=True, exist_ok=True)
                    asset.write_bytes(b"probe-only")
            runner = CONF.LocalAiRunner(root, root)
            self.assertEqual(runner.probe("ppocr-v4"), (True, ""))
            for tier in ("v6Tiny", "v6Small", "v6Medium"):
                self.assertEqual(runner.probe(tier), (True, ""))
            # Part 4: a non-PP-OCR registrant is exercised through the same
            # conformance probe/SKIP path as every other plugin.
            example = CONF._row_observation(runner, "example-non-ppocr", None)
            self.assertEqual(example.status, CONF.STATUS_SKIP)
            self.assertIn("example-only", example.reason)


if __name__ == "__main__":
    unittest.main(verbosity=2)
