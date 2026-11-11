#!/usr/bin/env python3
"""Regression tests for `test/runners/conformance.py` (RW-08).

The harness must enumerate the whole channel x tier/vendor matrix, keep every
cell in the report, and never turn an unavailable channel, a missing golden or a
fallback into `PASS`. Device/vendor execution cannot happen on a CI host, so the
runners are replaced with fakes; decoding, attribution, golden comparison and
report writing are exercised directly.

    python3 test/scripts/test_conformance.py
"""

import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SDK_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = SDK_ROOT / "test" / "runners" / "conformance.py"

SPEC = importlib.util.spec_from_file_location("conformance", MODULE_PATH)
conf = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = conf
SPEC.loader.exec_module(conf)


def make_png(path: Path, width=2, height=2, rgb=b"\xff\x00\x00\x00\xff\x00\x00\x00\xff\xff\xff\xff"):
    rows = b""
    stride = width * 3
    for row in range(height):
        rows += b"\x00" + rgb[row * stride:(row + 1) * stride]
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + b"\x00\x00\x00\x00"
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def run_quietly(func, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = func(argv)
    return code, err.getvalue()


class FakeRunner(conf.ChannelRunner):
    def __init__(self, channel="system", keys=("default",), observation=None,
                 probe_ok=True, probe_reason="", run_error=None):
        self.channel = channel
        self._keys = list(keys)
        self.observation = observation or conf.Observation(
            status=conf.STATUS_PASS, selected_channel=channel, blocks=1, text="hello")
        self.probe_ok = probe_ok
        self.probe_reason = probe_reason
        self.run_error = run_error
        self.calls = []

    def keys(self):
        return list(self._keys)

    def probe(self, key):
        self.calls.append(("probe", key))
        return self.probe_ok, self.probe_reason

    def run(self, key, fixture):
        self.calls.append(("run", key, fixture.name))
        if self.run_error:
            raise self.run_error
        return self.observation


class BaseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylin-conformance-test-")
        self.tmp = Path(self._tmp.name)
        self.fixtures = self.tmp / "testfiles"
        self.fixtures.mkdir()
        (self.fixtures / "alpha.jpg").write_bytes(b"jpeg-placeholder")
        (self.fixtures / "alpha.txt").write_text("label", encoding="utf-8")
        self.report = self.tmp / "report.json"
        self.golden = self.tmp / "golden.json"
        self._original_runners = conf._runners

    def tearDown(self):
        conf._runners = self._original_runners
        self._tmp.cleanup()

    def run_cli(self, runners, extra=(), cases="ALL"):
        conf._runners = lambda args: runners
        argv = ["--cases", cases, "--fixtures", str(self.fixtures),
                "--golden", str(self.golden), "--report", str(self.report), *extra]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = conf.main(argv)
        return code, out.getvalue(), err.getvalue()

    def write_golden(self, payload):
        self.golden.write_text(json.dumps(payload), encoding="utf-8")

    def load_report(self):
        return json.loads(self.report.read_text(encoding="utf-8"))


class MatrixTests(BaseCase):
    def test_every_channel_and_tier_is_enumerated(self):
        self.assertEqual(conf.SystemRunner().keys(), ["default"])
        self.assertEqual(conf.LocalAiRunner(None, self.tmp).keys(), list(conf.TIERS))
        self.assertEqual(conf.CloudRunner(self.tmp).keys(), list(conf.VENDORS))
        self.assertEqual(len(conf.TIERS), 3)
        self.assertEqual(len(conf.VENDORS), 2)

    def test_all_cells_reported_and_skips_never_pass(self):
        runners = [
            FakeRunner("system", probe_ok=False, probe_reason="no host bridge"),
            FakeRunner("localAi", keys=conf.TIERS, probe_ok=False, probe_reason="no assets"),
            FakeRunner("cloud", keys=conf.VENDORS, probe_ok=False, probe_reason="no creds"),
        ]
        code, out, _ = self.run_cli(runners)
        report = self.load_report()
        # All six cells skipped: the report is complete (so the matrix is
        # visible) but the run measured nothing, so it must not exit zero.
        self.assertEqual(code, 1)
        self.assertEqual(len(report["cells"]), 1 + 3 + 2)
        self.assertEqual(report["summary"]["PASS"], 0)
        self.assertEqual(report["summary"]["SKIP"], 6)
        self.assertIn("SKIP-with-reason: no assets", out)

    def test_probe_skip_reason_is_preserved(self):
        code, _, _ = self.run_cli(
            [FakeRunner("system", probe_ok=False, probe_reason="no bridge")])
        cell = self.load_report()["cells"][0]
        self.assertEqual(cell["status"], conf.STATUS_SKIP)
        self.assertIn("no bridge", cell["reason"])
        self.assertNotIn("no golden", cell["reason"])

    def test_raise_with_skip_prefix_is_skip_not_fail(self):
        runner = FakeRunner(run_error=RuntimeError("SKIP-with-reason: no stdlib JPEG decoder"))
        code, _, _ = self.run_cli([runner])
        cell = self.load_report()["cells"][0]
        self.assertEqual(cell["status"], conf.STATUS_SKIP)
        self.assertEqual(code, 1)  # skip is not a pass; nothing was measured

    def test_runtime_error_is_fail(self):
        runner = FakeRunner(run_error=RuntimeError("driver crashed"))
        code, _, _ = self.run_cli([runner])
        self.assertEqual(self.load_report()["cells"][0]["status"], conf.STATUS_FAIL)
        self.assertEqual(code, 1)


class DatasetTests(BaseCase):
    DATA = b"dataset-pixels"

    def add_manifest(self, digest=None, status="approved"):
        import hashlib
        data = self.DATA
        (self.tmp / "alpha.jpg").write_bytes(data)
        (self.fixtures / "alpha.jpg").write_bytes(data)
        entry = {
            "label_file": "alpha.label.json",
            "image_name": "alpha.jpg",
            "page_images": ["alpha.jpg"],
            "page_image_sha256": {"alpha.jpg": digest
                                  or hashlib.sha256(data).hexdigest()},
            "label_text": "hello",
            "review_status": status,
            "reviewer": "reviewer-a",
            "review_time": "2026-11-01T09:00:00+08:00",
            "source": "ocr_label:rapidocr",
        }
        sidecar = {
            "schema_version": "1.0",
            "image_name": "alpha.jpg",
            "page_images": ["alpha.jpg"],
            "label_text": "hello",
            "review_status": status,
            "reviewer": "reviewer-a",
            "review_time": "2026-11-01T09:00:00+08:00",
            "source": "ocr_label:rapidocr",
        }
        (self.tmp / "alpha.label.json").write_text(
            json.dumps(sidecar), encoding="utf-8")
        manifest = {
            "schema_version": "1.0",
            "dataset_version": "ds-1",
            "engine_version": "rapidocr-3.3.0",
            "source": "ocr_label:rapidocr",
            "generated_at": "2026-11-01T09:00:00+08:00",
            "image_count": 1,
            "approved_count": 0 if status != "approved" else 1,
            "labels": [entry],
        }
        path = self.tmp / "dataset.manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def test_approved_dataset_records_provenance(self):
        manifest = self.add_manifest()
        code, _, _ = self.run_cli(
            [FakeRunner(probe_ok=False, probe_reason="no bridge")],
            extra=["--dataset", str(manifest)])
        report = self.load_report()
        self.assertEqual(code, 1)  # provenance recorded, but no cell executed
        self.assertEqual(report["dataset"]["dataset_version"], "ds-1")
        self.assertEqual(report["cells"][0]["dataset_version"], "ds-1")
        self.assertEqual(report["cells"][0]["gt_source"], "ocr_label:approved")
        self.assertEqual(report["dataset_coverage"], {"covered": 1, "selected": 1})

    def test_bad_dataset_fails_before_any_run(self):
        manifest = self.add_manifest(digest="0" * 64)
        runner = FakeRunner()
        code, _, err = self.run_cli([runner], extra=["--dataset", str(manifest)])
        self.assertEqual(code, 1)
        self.assertIn("dataset intake failed", err)
        self.assertEqual(runner.calls, [])

    def test_unapproved_dataset_fails_strict(self):
        manifest = self.add_manifest(status="pending")
        code, _, err = self.run_cli([FakeRunner()], extra=["--dataset", str(manifest)])
        self.assertEqual(code, 1)
        self.assertIn("not approved", err)

    def test_dataset_bytes_must_match_the_fixture(self):
        manifest = self.add_manifest()
        (self.fixtures / "alpha.jpg").write_bytes(b"different-pixels")
        code, _, err = self.run_cli([FakeRunner()], extra=["--dataset", str(manifest)])
        self.assertEqual(code, 1)
        self.assertIn("fixture sha256", err)

    def test_dataset_must_cover_the_selected_fixtures(self):
        manifest = self.add_manifest()
        (self.fixtures / "alpha.jpg").unlink()
        (self.fixtures / "beta.jpg").write_bytes(b"beta")
        code, _, err = self.run_cli([FakeRunner()], extra=["--dataset", str(manifest)])
        self.assertEqual(code, 1)
        self.assertIn("no selected fixture is covered", err)

    def test_ambiguous_fixture_stem_is_rejected(self):
        manifest = self.add_manifest()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        import hashlib
        png = b"alpha-png-pixels"
        (self.tmp / "alpha.png").write_bytes(png)
        second = dict(data["labels"][0])
        second["label_file"] = "alpha_png.label.json"
        second["image_name"] = "alpha.png"
        second["page_images"] = ["alpha.png"]
        second["page_image_sha256"] = {
            "alpha.png": hashlib.sha256(png).hexdigest()}
        sidecar = json.loads(
            (self.tmp / "alpha.label.json").read_text(encoding="utf-8"))
        sidecar.update({"image_name": "alpha.png", "page_images": ["alpha.png"]})
        (self.tmp / "alpha_png.label.json").write_text(
            json.dumps(sidecar), encoding="utf-8")
        data["labels"].append(second)
        data["image_count"] = 2
        data["approved_count"] = 2
        manifest.write_text(json.dumps(data), encoding="utf-8")
        code, _, err = self.run_cli([FakeRunner()], extra=["--dataset", str(manifest)])
        self.assertEqual(code, 1)
        self.assertIn("ambiguous", err)

    def test_legacy_txt_is_not_approved_provenance(self):
        code, _, _ = self.run_cli([FakeRunner()])
        self.assertEqual(self.load_report()["cells"][0]["gt_source"],
                         "legacy/unaudited")

    def test_unlabeled_fixture_is_performance_only(self):
        (self.fixtures / "beta.jpg").write_bytes(b"beta")
        code, _, _ = self.run_cli([FakeRunner()])
        report = self.load_report()
        beta = [cell for cell in report["cells"] if cell["fixture"] == "beta"]
        self.assertTrue(beta)
        self.assertEqual(beta[0]["gt_source"], "none/performance-only")


class GoldenTests(BaseCase):
    def test_pass_requires_matching_golden(self):
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        code, _, _ = self.run_cli([FakeRunner()])
        cell = self.load_report()["cells"][0]
        self.assertEqual(cell["status"], conf.STATUS_PASS)
        self.assertEqual(code, 0)

    def test_output_without_golden_is_skip(self):
        code, _, _ = self.run_cli([FakeRunner()])
        cell = self.load_report()["cells"][0]
        self.assertEqual(cell["status"], conf.STATUS_SKIP)
        self.assertIn("no golden", cell["reason"])

    def test_golden_mismatch_is_fail(self):
        self.write_golden({"system": {"alpha": {"blocks": 2, "text": "hello"}}})
        code, _, _ = self.run_cli([FakeRunner()])
        self.assertEqual(self.load_report()["cells"][0]["status"], conf.STATUS_FAIL)
        self.assertEqual(code, 1)

    def test_text_mismatch_is_fail(self):
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "goodbye"}}})
        code, _, _ = self.run_cli([FakeRunner()])
        self.assertEqual(code, 1)

    def test_write_golden_then_verify(self):
        code, _, _ = self.run_cli([FakeRunner()], extra=("--write-golden",))
        self.assertEqual(code, 0)
        saved = json.loads(self.golden.read_text(encoding="utf-8"))
        self.assertEqual(saved["system"]["alpha"], {"blocks": 1, "text": "hello"})
        code, _, _ = self.run_cli([FakeRunner()])
        self.assertEqual(code, 0)
        self.assertEqual(self.load_report()["cells"][0]["status"], conf.STATUS_PASS)


class AttributionTests(BaseCase):
    def test_wrong_selected_channel_is_fail(self):
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        runner = FakeRunner(observation=conf.Observation(
            status=conf.STATUS_PASS, selected_channel="cloud", blocks=1, text="hello"))
        code, _, _ = self.run_cli([runner])
        cell = self.load_report()["cells"][0]
        self.assertEqual(cell["status"], conf.STATUS_FAIL)
        self.assertIn("selected_channel", cell["reason"])

    def test_fallback_used_is_fail(self):
        runner = FakeRunner(observation=conf.Observation(
            status=conf.STATUS_PASS, selected_channel="system", fallback_used=True,
            blocks=1, text="hello"))
        code, _, _ = self.run_cli([runner])
        self.assertEqual(self.load_report()["cells"][0]["status"], conf.STATUS_FAIL)

    def test_orientation_mismatch_is_fail(self):
        (self.fixtures / "alpha_CCW90.png").write_bytes(b"png")
        (self.fixtures / "alpha_CCW90.txt").write_text("label", encoding="utf-8")
        runner = FakeRunner(observation=conf.Observation(
            status=conf.STATUS_PASS, selected_channel="system", blocks=1, text="hello",
            orientation="CW0"))
        self.write_golden({"system": {"alpha_CCW90": {"blocks": 1, "text": "hello"}}})
        code, _, _ = self.run_cli([runner])
        cells = self.load_report()["cells"]
        self.assertEqual(len(cells), 2)
        alpha_ccw = next(cell for cell in cells if cell["fixture"] == "alpha_CCW90")
        self.assertEqual(alpha_ccw["status"], conf.STATUS_FAIL)


class DecoderTests(BaseCase):
    def test_png_round_trip(self):
        path = self.tmp / "tiny.png"
        make_png(path)
        rgb, width, height = conf.decode_png(path)
        self.assertEqual((width, height), (2, 2))
        self.assertEqual(len(rgb), 2 * 2 * 3)

    def test_ppm_round_trip(self):
        path = self.tmp / "tiny.ppm"
        path.write_bytes(b"P6\n2 2\n255\n" + bytes(range(12)))
        rgb, width, height = conf.decode_ppm(path)
        self.assertEqual((width, height, len(rgb)), (2, 2, 12))

    def test_jpeg_needs_skipped_external_decoder(self):
        with self.assertRaises(conf.UnsupportedImage):
            conf.decode_image(self.fixtures / "alpha.jpg")


class ProbeTests(BaseCase):
    def test_localai_skips_without_lib_or_manifest(self):
        models = self.tmp / "models"
        models.mkdir()
        online, reason = conf.LocalAiRunner(None, models).probe("v6Tiny")
        self.assertFalse(online)
        self.assertIn("--lib-dir", reason)
        lib = self.tmp / "lib"
        lib.mkdir()
        (lib / "kylin_ocr.dll").write_bytes(b"")
        online, reason = conf.LocalAiRunner(lib, models).probe("v6Tiny")
        self.assertFalse(online)
        self.assertIn("SKIP-with-reason", reason)

    def test_cloud_skips_without_credentials_and_refuses_real_images(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            online, reason = conf.CloudRunner(self.tmp).probe("deepseek")
        self.assertFalse(online)
        self.assertIn("KYLIN_CLOUD_ENDPOINT", reason)

        env = {"KYLIN_CLOUD_ENDPOINT": "http://127.0.0.1:9",
               "KYLIN_CLOUD_TOKEN": "t", "KYLIN_CLOUD_PROFILE_DEEPSEEK": "p"}
        with mock.patch.dict(os.environ, env, clear=True):
            online, reason = conf.CloudRunner(self.tmp / "synthetic").probe("deepseek")
        self.assertTrue(online, reason)
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError) as caught:
                conf.CloudRunner(self.tmp / "synthetic").run("deepseek", self._fixture())
        self.assertIn("SKIP-with-reason", str(caught.exception))

    def _fixture(self):
        bundle = conf.device_harness.scan_fixtures(self.fixtures, cases="ALL")
        return bundle.fixtures[0]


class ReportPathTests(BaseCase):
    def test_report_inside_repo_is_refused(self):
        runner = FakeRunner()
        conf._runners = lambda args: [runner]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = conf.main(["--cases", "ALL", "--fixtures", str(self.fixtures),
                              "--report", str(SDK_ROOT / "dist" / "conformance.json")])
        self.assertEqual(code, 1)
        self.assertIn("inside the repo", err.getvalue())

    def test_report_has_summary_and_hashes(self):
        code, _, _ = self.run_cli([FakeRunner(probe_ok=False)])
        report = self.load_report()
        self.assertEqual(code, 1)  # a lone skip is still an unmeasured run
        self.assertEqual(report["summary"]["SKIP"], 1)
        self.assertEqual(report["fixtures"][0]["name"], "alpha")
        self.assertEqual(len(report["fixtures"][0]["sha256"]), 64)
        self.assertEqual(report["cells"][0]["fallback_chain"], [])


class UnmeasuredRunTests(BaseCase):
    """TODO-010: an empty or all-skipped run must fail, with the reason on record."""

    def test_all_skipped_run_fails_with_an_explicit_reason(self):
        code, _, err = self.run_cli(
            [FakeRunner(probe_ok=False, probe_reason="no bridge")])
        summary = self.load_report()["summary"]
        self.assertEqual(code, 1)
        self.assertEqual(summary["executed"], 0)
        self.assertEqual(summary["verdict"], "UNMEASURED")
        self.assertIn("unmeasured", summary["verdict_reason"])
        self.assertIn("unmeasured", err)

    def test_empty_report_fails(self):
        code, _, _ = self.run_cli([FakeRunner(keys=())])
        summary = self.load_report()["summary"]
        self.assertEqual(code, 1)
        self.assertEqual(summary["verdict"], "UNMEASURED")
        self.assertIn("empty", summary["verdict_reason"])

    def test_measured_run_keeps_its_exit_code(self):
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        code, _, _ = self.run_cli([FakeRunner()])
        summary = self.load_report()["summary"]
        self.assertEqual(code, 0)
        self.assertEqual(summary["executed"], 1)
        self.assertEqual(summary["verdict"], "MEASURED")
        self.assertEqual(summary["verdict_reason"], "")

    def test_mixed_run_with_skips_still_passes(self):
        # The common real configuration: one channel is provisioned, the others
        # are not. Skips must not drag a measured run down.
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        code, _, _ = self.run_cli([
            FakeRunner(),
            FakeRunner("cloud", keys=("deepseek",), probe_ok=False,
                       probe_reason="no creds"),
        ])
        summary = self.load_report()["summary"]
        self.assertEqual(code, 0)
        self.assertEqual(summary["verdict"], "MEASURED")
        self.assertEqual(summary["executed"], 1)
        self.assertEqual(summary["SKIP"], 1)

    def test_measured_failure_is_still_a_failure(self):
        self.write_golden({"system": {"alpha": {"blocks": 2, "text": "hello"}}})
        code, _, _ = self.run_cli([FakeRunner()])
        summary = self.load_report()["summary"]
        self.assertEqual(code, 1)
        self.assertEqual(summary["verdict"], "MEASURED")


class BenchmarkGateTests(BaseCase):
    """`--cases benchmark` is the decision input: it needs an approved dataset."""

    DATA = b"dataset-pixels"

    def _manifest(self):
        import hashlib
        (self.tmp / "alpha.jpg").write_bytes(self.DATA)
        (self.fixtures / "alpha.jpg").write_bytes(self.DATA)
        entry = {
            "label_file": "alpha.label.json",
            "image_name": "alpha.jpg",
            "page_images": ["alpha.jpg"],
            "page_image_sha256": {"alpha.jpg": hashlib.sha256(self.DATA).hexdigest()},
            "label_text": "hello",
            "review_status": "approved",
            "reviewer": "reviewer-a",
            "review_time": "2026-11-01T09:00:00+08:00",
            "source": "ocr_label:rapidocr",
        }
        sidecar = {
            "schema_version": "1.0",
            "image_name": "alpha.jpg",
            "page_images": ["alpha.jpg"],
            "label_text": "hello",
            "review_status": "approved",
            "reviewer": "reviewer-a",
            "review_time": "2026-11-01T09:00:00+08:00",
            "source": "ocr_label:rapidocr",
        }
        (self.tmp / "alpha.label.json").write_text(json.dumps(sidecar), encoding="utf-8")
        manifest = {
            "schema_version": "1.0",
            "dataset_version": "ds-1",
            "engine_version": "rapidocr-3.3.0",
            "source": "ocr_label:rapidocr",
            "generated_at": "2026-11-01T09:00:00+08:00",
            "image_count": 1,
            "approved_count": 1,
            "labels": [entry],
        }
        path = self.tmp / "dataset.manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def _scorer(self):
        path = self.tmp / "score_ocr.py"
        path.write_text(
            "import argparse, json\n"
            "p = argparse.ArgumentParser()\n"
            "p.add_argument('--input'); p.add_argument('--output')\n"
            "p.add_argument('--hypothesis-dir'); p.add_argument('--hypothesis-suffix')\n"
            "p.add_argument('--json-out'); p.add_argument('--require-approved', "
            "action='store_true')\n"
            "a = p.parse_args()\n"
            "open(a.json_out, 'w').write(json.dumps({'schema_version': '1.0',\n"
            "  'labels_scored': 1, 'labels_skipped': [],\n"
            "  'summary': {'raw': {'accuracy': 0.95},\n"
            "              'normalized': {'accuracy': 0.5}}}))\n",
            encoding="utf-8")
        return path

    def test_benchmark_without_dataset_fails_before_any_run(self):
        runner = FakeRunner()
        code, _, err = self.run_cli([runner], cases="benchmark")
        self.assertEqual(code, 1)
        self.assertIn("needs --dataset", err)
        self.assertEqual(runner.calls, [])

    def test_regression_still_runs_without_a_dataset(self):
        code, _, _ = self.run_cli([FakeRunner(probe_ok=False)], cases="regression")
        self.assertEqual(code, 1)  # it ran, but only skipped: unmeasured
        self.assertEqual(self.load_report()["cases"], "regression")

    def test_pass_writes_hypothesis_and_raw_scores(self):
        manifest = self._manifest()
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        hypotheses = self.tmp / "hypotheses"
        scores = self.tmp / "scores"
        code, _, err = self.run_cli(
            [FakeRunner()], cases="benchmark",
            extra=["--dataset", str(manifest), "--hypotheses-dir", str(hypotheses),
                   "--scorer", str(self._scorer()), "--scores-out", str(scores)])
        self.assertEqual(code, 0, err)
        written = list(hypotheses.rglob("*.kylinocr.txt"))
        self.assertTrue(written)
        self.assertEqual(written[0].read_text(encoding="utf-8"), "hello")
        payload = json.loads((scores / "system_default.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["summary"]["raw"], {"accuracy": 0.95})

    def test_scores_feed_the_benchmark_report(self):
        """The conformance output + score files are a valid report input."""
        import benchmark_report
        manifest = self._manifest()
        self.write_golden({"system": {"alpha": {"blocks": 1, "text": "hello"}}})
        scores = self.tmp / "scores"
        code, _, err = self.run_cli(
            [FakeRunner()], cases="benchmark",
            extra=["--dataset", str(manifest), "--scorer", str(self._scorer()),
                   "--scores-out", str(scores)])
        self.assertEqual(code, 0, err)
        out = self.tmp / "report"
        code, err = run_quietly(benchmark_report.main, [
            "--conformance", str(self.report),
            "--score", f"system:default={scores / 'system_default.json'}",
            "--output-dir", str(out)])
        self.assertEqual(code, 0, err)
        report_path = next(out.rglob("benchmark-report.json"))
        payload = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["dataset"]["dataset_version"], "ds-1")

    def test_runtime_output_inside_repo_is_refused(self):
        manifest = self._manifest()
        code, _, err = self.run_cli(
            [FakeRunner()], cases="benchmark",
            extra=["--dataset", str(manifest),
                   "--hypotheses-dir", str(SDK_ROOT / "test" / "hypotheses")])
        self.assertEqual(code, 1)
        self.assertIn("inside the repo", err)

    def test_scores_out_requires_a_scorer(self):
        manifest = self._manifest()
        code, _, err = self.run_cli(
            [FakeRunner()], cases="benchmark",
            extra=["--dataset", str(manifest),
                   "--scores-out", str(self.tmp / "scores.json")])
        self.assertEqual(code, 1)
        self.assertIn("requires --scorer", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
