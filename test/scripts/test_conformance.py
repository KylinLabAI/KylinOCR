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

    def run_cli(self, runners, extra=()):
        conf._runners = lambda args: runners
        argv = ["--cases", "ALL", "--fixtures", str(self.fixtures),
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
        self.assertEqual(code, 0)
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
        self.assertEqual(code, 0)

    def test_runtime_error_is_fail(self):
        runner = FakeRunner(run_error=RuntimeError("driver crashed"))
        code, _, _ = self.run_cli([runner])
        self.assertEqual(self.load_report()["cells"][0]["status"], conf.STATUS_FAIL)
        self.assertEqual(code, 1)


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
        self.assertEqual(code, 0)
        self.assertEqual(report["summary"]["SKIP"], 1)
        self.assertEqual(report["fixtures"][0]["name"], "alpha")
        self.assertEqual(len(report["fixtures"][0]["sha256"]), 64)
        self.assertEqual(report["cells"][0]["fallback_chain"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
