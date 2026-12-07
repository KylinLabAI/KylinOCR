#!/usr/bin/env python3
"""Regression tests for `test/runners/generate_review_bundle.py` (TODO-033).

Stdlib only; every fixture lives under the system temp folder. Run directly:

    python3 test/scripts/test_generate_review_bundle.py
"""

import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
RUNNERS = SDK_ROOT / "test" / "runners"

for _name in ("benchmark_report", "generate_review_bundle"):
    _spec = importlib.util.spec_from_file_location(
        _name, RUNNERS / f"{_name}.py")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_spec.name] = _module
    _spec.loader.exec_module(_module)

grb = sys.modules["generate_review_bundle"]
br = sys.modules["benchmark_report"]


class GeneratorTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylin-review-bundle-")
        self.evidence = Path(self._tmp.name) / "evidence"
        self.output = Path(self._tmp.name) / "out"
        self.evidence.mkdir(parents=True)
        self.catalog = [
            {"id": "system/apple-vision", "type": "system"},
            {"id": "localAi/ppocr-v6-tiny", "type": "localAi"},
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, payload) -> None:
        (self.evidence / name).write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def valid_evidence(self) -> None:
        self.write("device_harness.json", {
            "run_id": "dev-run", "cases": "benchmark",
            "dataset_version": "ds-1",
            "fixtures": [{"name": "alpha", "sha256": "a" * 64}],
            "results": [{
                "transport": "ios-sim", "status": "PASS", "reason": "",
                "descriptor_id": "localAi/ppocr-v6-tiny",
                "dataset_version": "ds-1",
                "cases": [{"case": "alpha", "status": "PASS", "blocks": 2,
                           "text": "recognized", "latency_ms": 100,
                           "descriptor_id": "localAi/ppocr-v6-tiny",
                           "dataset_version": "ds-1",
                           "fixture_sha256": "a" * 64}],
                "residue": [], "fixture_skips": [],
            }],
        })
        self.write("score--device%3Aios-sim.json", {
            "summary": {"raw": {"cer": 0.2}}, "dataset_version": "ds-1"})
        self.write("pins.json", {"platform.os": "darwin",
                                 "device.id": "iphone-17"})

    def run_cli(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = grb.main(["--evidence-dir", str(self.evidence),
                             "--output-dir", str(self.output),
                             "--catalog", str(self._write_catalog()),
                             *extra])
        return code, out.getvalue(), err.getvalue()

    def bundle_dir(self, stdout: str) -> Path:
        return Path(stdout.strip().splitlines()[-1])

    def _write_catalog(self) -> str:
        path = Path(self._tmp.name) / "catalog.json"
        path.write_text(json.dumps(self.catalog), encoding="utf-8")
        return str(path)


class HappyPathTests(GeneratorTestCase):
    def test_valid_evidence_produces_the_full_bundle(self):
        self.valid_evidence()
        code, out, _ = self.run_cli("--run-id", "review-1",
                                    "--device-id", "iphone-17")
        self.assertEqual(code, 0, out)
        bundle = self.bundle_dir(out)
        for name in ("benchmark-report.json", "benchmark-report.md",
                     "review-summary.md"):
            self.assertTrue((bundle / name).is_file(), name)
        report = json.loads((bundle / "benchmark-report.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["pins"]["platform"]["os"], "darwin")
        self.assertEqual(report["pins"]["device"]["id"], "iphone-17")
        summary = (bundle / "review-summary.md").read_text(encoding="utf-8")
        self.assertIn("## Measured rows", summary)
        self.assertIn("ppocr-v6-tiny", summary)
        self.assertIn("0.2", summary)

    def test_outputs_go_only_to_the_output_dir(self):
        self.valid_evidence()
        before = {p for p in self.evidence.iterdir()}
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        after = {p for p in self.evidence.iterdir()}
        self.assertEqual(before, after)
        root = Path(self._tmp.name)
        strays = [p for p in root.rglob("benchmark-report.*")
                  if self.output not in p.parents]
        self.assertEqual(strays, [])


class FailClosedTests(GeneratorTestCase):
    def test_empty_evidence_dir_is_rejected(self):
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("no evidence", err)
        self.assertFalse(self.output.exists())

    def test_missing_scores_are_rejected(self):
        self.write("device_harness.json", {"results": []})
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("no score files", err)
        self.assertFalse(self.output.exists())

    def test_unreadable_json_is_rejected(self):
        (self.evidence / "device_harness.json").write_text("{broken",
                                                           encoding="utf-8")
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertFalse(self.output.exists())

    def test_mixed_dataset_versions_are_rejected(self):
        self.valid_evidence()
        payload = json.loads(
            (self.evidence / "score--device%3Aios-sim.json")
            .read_text(encoding="utf-8"))
        payload["dataset_version"] = "ds-2"
        self.write("score--device%3Aios-sim.json", payload)
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("mixes dataset versions", err)
        self.assertFalse(self.output.exists())

    def test_malformed_device_report_is_rejected(self):
        self.valid_evidence()
        payload = json.loads((self.evidence / "device_harness.json")
                             .read_text(encoding="utf-8"))
        del payload["results"]
        self.write("device_harness.json", payload)
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("no results list", err)
        self.assertFalse(self.output.exists())

    def test_credential_looking_fields_are_rejected(self):
        self.valid_evidence()
        payload = json.loads((self.evidence / "device_harness.json")
                             .read_text(encoding="utf-8"))
        payload["api_key"] = "dummy-not-a-real-secret"
        self.write("device_harness.json", payload)
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("credential", err.lower())
        self.assertFalse(self.output.exists())

    def test_measured_descriptor_absent_from_catalog_fails(self):
        self.valid_evidence()
        path = Path(self._tmp.name) / "catalog.json"
        path.write_text(json.dumps([{"id": "cloud/new", "type": "cloud"}]),
                        encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            code = grb.main(
                ["--evidence-dir", str(self.evidence),
                 "--output-dir", str(self.output), "--catalog", str(path)])
        self.assertEqual(code, 1)
        self.assertIn("not in facade catalog", err.getvalue())
        self.assertFalse(self.output.exists())


class ReviewSummaryTests(GeneratorTestCase):
    def test_summary_lists_skip_reason_and_open_questions(self):
        self.valid_evidence()
        self.write("conformance.json", {
            "run_id": "conf-run", "cases": "benchmark",
            "dataset": {"dataset_version": "ds-1"},
            "cells": [{"channel": "system", "tier_or_vendor": "apple-vision",
                       "descriptor_id": "system/apple-vision",
                       "status": "SKIP",
                       "reason": "SKIP-with-reason: no host bridge",
                       "fixture": "alpha"}]})
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        bundle = self.bundle_dir(out)
        summary = (bundle / "review-summary.md").read_text(encoding="utf-8")
        self.assertIn("## SKIP-with-reason rows", summary)
        self.assertIn("apple-vision", summary)
        self.assertIn("no host bridge", summary)
        self.assertIn("## Open questions", summary)


if __name__ == "__main__":
    unittest.main()
