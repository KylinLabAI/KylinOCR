#!/usr/bin/env python3
"""Regression tests for `test/runners/device_harness.py`.

The harness exists to make a device run trustworthy: it must always tear the
device down, must never report `PASS` for a skipped or empty run, and must fail
on device residue even when the OCR run itself succeeded. None of that can be
exercised on a CI host, so the transports are replaced with fakes and the
lifecycle is asserted directly.

Stdlib only, no device, no toolchain, no network. Every fixture lives under the
system temp folder. Run it directly or via `scripts/build.py test`:

    python3 test/scripts/test_device_harness.py
"""

import hashlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SDK_ROOT = Path(__file__).resolve().parents[2]
HARNESS_PATH = SDK_ROOT / "test" / "runners" / "device_harness.py"

SPEC = importlib.util.spec_from_file_location("device_harness", HARNESS_PATH)
dh = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = dh  # dataclasses resolve their module through sys.modules
SPEC.loader.exec_module(dh)


class HarnessTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylin-harness-test-")
        self.tmp = Path(self._tmp.name)
        self.fixtures_dir = self.tmp / "testfiles"
        self.fixtures_dir.mkdir()
        for name, label in (("alpha", "alpha text"), ("beta", "beta text")):
            image = self.fixtures_dir / f"{name}.jpg"
            image.write_bytes(f"{name}-image-payload".encode())
            (self.fixtures_dir / f"{name}.txt").write_text(label, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def bundle(self, cases="ALL"):
        return dh.scan_fixtures(self.fixtures_dir, cases=cases)

    def payload(self, names=("alpha", "beta"), blocks=3):
        return [{"case": name, "status": "PASS", "blocks": blocks,
                 "latency_ms": 12, "text": f"{name} text"} for name in names]


class FakeTransport(dh.Transport):
    name = "fake"

    def __init__(self, probe_ok=True, probe_reason="", results=None,
                 run_error=None, cleanup_error=None, residue_items=None):
        super().__init__(dh.CommandRunner())
        self.probe_ok = probe_ok
        self.probe_reason = probe_reason
        self.results = results or []
        self.run_error = run_error
        self.cleanup_error = cleanup_error
        self.residue_items = residue_items or []
        self.calls = []

    def probe(self):
        self.calls.append("probe")
        return self.probe_ok, self.probe_reason

    def install(self):
        self.calls.append("install")

    def push(self, bundle, staging):
        self.calls.append("push")
        bundle.stage(staging)

    def run_cases(self, bundle, timeout_s=900):
        self.calls.append("run")
        if self.run_error:
            raise self.run_error
        return self.results

    def cleanup(self):
        self.calls.append("cleanup")
        if self.cleanup_error:
            raise self.cleanup_error

    def residue(self):
        self.calls.append("residue")
        return list(self.residue_items)


class FixtureScanTests(HarnessTestCase):
    def test_pairs_labels_and_skips_pdf_and_unselected_labels(self):
        (self.fixtures_dir / "original.pdf").write_bytes(b"%PDF-1.4")
        (self.fixtures_dir / "orphan.txt").write_text("no image", encoding="utf-8")
        bundle = self.bundle()
        self.assertEqual(bundle.names, ["alpha", "beta"])
        reasons = {item["name"]: item["reason"] for item in bundle.skipped}
        self.assertEqual(reasons["original.pdf"], "pdf originals are not OCR inputs")
        self.assertEqual(reasons["orphan.txt"], "label without a selected image")
        self.assertEqual(bundle.fixtures[0].sha256,
                         hashlib.sha256((self.fixtures_dir / "alpha.jpg").read_bytes()).hexdigest())

    def test_unlabeled_image_is_performance_only(self):
        (self.fixtures_dir / "gamma.png").write_bytes(b"png")
        bundle = self.bundle()
        self.assertEqual(bundle.names, ["alpha", "beta", "gamma"])
        self.assertEqual(bundle.performance_only, ["gamma"])
        staged = bundle.stage(self.tmp / "staged")
        self.assertEqual(sorted(path.name for path in staged.iterdir()),
                         ["alpha.jpg", "alpha.txt", "beta.jpg", "beta.txt", "gamma.png"])

    def test_empty_label_fails_fast(self):
        (self.fixtures_dir / "alpha.txt").write_text("\n   \n", encoding="utf-8")
        with self.assertRaises(dh.FixtureBundleError) as caught:
            self.bundle()
        self.assertIn("empty", str(caught.exception))

    def test_expected_json_is_rejected(self):
        (self.fixtures_dir / "alpha.expected.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(dh.FixtureBundleError) as caught:
            self.bundle()
        self.assertIn("expected.json", str(caught.exception))

    def test_size_cap_is_enforced(self):
        with self.assertRaises(dh.FixtureBundleError) as caught:
            dh.scan_fixtures(self.fixtures_dir, cases="ALL", max_total_bytes=10)
        self.assertIn("cap", str(caught.exception))

    def test_unknown_case_list_is_rejected(self):
        with self.assertRaises(dh.FixtureBundleError):
            dh.scan_fixtures(self.fixtures_dir, cases="no-such-list")


class LifecycleTests(HarnessTestCase):
    def run_one(self, transport):
        work_dir = self.tmp / "work"
        work_dir.mkdir(exist_ok=True)
        return dh.run_transport(transport, self.bundle(), work_dir)

    def test_success_is_pass_and_tears_down(self):
        transport = FakeTransport(results=self.payload())
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_PASS)
        self.assertIn("cleanup", transport.calls)
        self.assertIn("residue", transport.calls)
        self.assertTrue(all(case["status"] == dh.STATUS_PASS for case in result.cases))
        self.assertFalse((self.tmp / "work" / "stage-fake").exists())

    def test_run_failure_still_tears_down(self):
        transport = FakeTransport(run_error=dh.TransportError("driver crashed"))
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_FAIL)
        self.assertIn("cleanup", transport.calls)
        self.assertIn("residue", transport.calls)
        self.assertIn("driver crashed", result.reason)

    def test_ios_transports_push_fixtures_before_install(self):
        for cls in (dh.SimctlTransport, dh.DevicectlTransport):
            with self.subTest(transport=cls.name):
                self.assertTrue(cls.push_before_install)
        self.assertFalse(getattr(dh.AdbTransport, "push_before_install", False))
        self.assertFalse(getattr(dh.HdcTransport, "push_before_install", False))

    def test_residue_after_success_fails_the_run(self):
        transport = FakeTransport(results=self.payload(),
                                  residue_items=["/data/local/tmp still holds files"])
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_FAIL)
        self.assertIn("residue", result.reason)

    def test_cleanup_failure_is_recorded_and_fails(self):
        transport = FakeTransport(results=self.payload(),
                                  cleanup_error=dh.TransportError("uninstall failed"))
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_FAIL)
        self.assertTrue(any("cleanup failed" in item for item in result.residue))

    def test_skip_is_never_pass(self):
        transport = FakeTransport(probe_ok=False, probe_reason="no adb device online")
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_SKIP)
        self.assertTrue(result.reason.startswith("SKIP-with-reason"))
        self.assertNotIn("cleanup", transport.calls)

    def test_ohos_skip_names_descriptor_and_missing_device(self):
        hap = self.tmp / "driver.hap"
        hap.write_bytes(b"stub hap")

        class NoDeviceCommands:
            def probe(self, argv):
                return True, ""

        transport = dh.HdcTransport(NoDeviceCommands(), hap=hap,
                                    bundle_name="tech.kylinlab.kylin.ocr.test")
        result = self.run_one(transport)
        payload = result.as_dict()
        self.assertEqual(payload["descriptor_id"], "system/ohos-core-vision")
        self.assertEqual(result.status, dh.STATUS_SKIP)
        self.assertIn("no ohos device connected", result.reason)

    def test_pass_without_blocks_fails(self):
        transport = FakeTransport(results=[{"case": "alpha", "status": "PASS", "blocks": 0},
                                           {"case": "beta", "status": "PASS", "blocks": 2}])
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_FAIL)
        self.assertIn("without OCR blocks", result.reason)

    def test_missing_case_result_fails(self):
        transport = FakeTransport(results=[{"case": "alpha", "status": "PASS", "blocks": 2}])
        result = self.run_one(transport)
        self.assertEqual(result.status, dh.STATUS_FAIL)
        self.assertIn("beta: no result returned", result.reason)

    def test_staging_directory_is_removed(self):
        transport = FakeTransport(results=self.payload())
        work_dir = self.tmp / "work2"
        work_dir.mkdir()
        dh.run_transport(transport, self.bundle(), work_dir)
        self.assertFalse((work_dir / "stage-fake").exists())


class AdbProbeTests(HarnessTestCase):
    def runner(self, stdout="", returncode=0):
        def exec_fn(argv, timeout):
            return dh.subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr="")
        return dh.CommandRunner(exec_fn=exec_fn)

    def transport(self, stdout="", returncode=0):
        apk = self.tmp / "driver.apk"
        apk.write_bytes(b"apk")
        return dh.AdbTransport(self.runner(stdout, returncode), apk)

    def test_online_device_probes_ready(self):
        online, reason = self.transport("List of devices attached\nemulator-5554\tdevice\n").probe()
        self.assertTrue(online, reason)

    def test_no_device_is_skip_reason(self):
        online, reason = self.transport("List of devices attached\n").probe()
        self.assertFalse(online)
        self.assertEqual(reason, "no adb device online")

    def test_missing_apk_is_skip_reason(self):
        transport = dh.AdbTransport(self.runner(), None)
        online, reason = transport.probe()
        self.assertFalse(online)
        self.assertIn("--android-apk", reason)


class SystemDriverContractTests(HarnessTestCase):
    DATASET_VERSION = "zhixia-7396f9a6d5ae"
    DESCRIPTOR = "system/apple-vision"

    def system_bundle(self):
        bundle = self.bundle()
        bundle.dataset_version = self.DATASET_VERSION
        return bundle

    def payload(self, bundle=None, descriptor=None):
        bundle = bundle or self.system_bundle()
        return [{
            "case": fixture.name,
            "status": "PASS",
            "blocks": 2,
            "text": f"{fixture.name} text",
            "latency_ms": 25,
            "descriptor_id": descriptor or self.DESCRIPTOR,
            "dataset_version": self.DATASET_VERSION,
            "fixture_sha256": fixture.sha256,
        } for fixture in bundle.fixtures]

    def assert_field_failure(self, mutation, needle):
        bundle = self.system_bundle()
        payload = self.payload(bundle)
        for item in payload:
            mutation(item)
        cases, failures = dh.evaluate_cases(payload, bundle, self.DESCRIPTOR)
        self.assertEqual(len(failures), 2)
        self.assertEqual([case["status"] for case in cases], ["FAIL", "FAIL"])
        self.assertIn(needle, failures[0])

    def test_complete_system_metadata_is_accepted(self):
        bundle = self.system_bundle()
        cases, failures = dh.evaluate_cases(
            self.payload(bundle), bundle, self.DESCRIPTOR)
        self.assertEqual(failures, [])
        self.assertEqual([case["status"] for case in cases], ["PASS", "PASS"])

    def test_each_system_metric_is_validated_independently(self):
        cases = (
            ("descriptor", lambda item: item.update(descriptor_id="bad"),
             "descriptor_id"),
            ("text", lambda item: item.update(text="  "), "OCR text"),
            ("latency", lambda item: item.update(latency_ms=0), "latency_ms"),
            ("nonfinite latency", lambda item: item.update(latency_ms=float("nan")),
             "finite positive latency_ms"),
            ("oversized latency", lambda item: item.update(latency_ms=10 ** 1000),
             "finite positive latency_ms"),
            ("dataset", lambda item: item.update(dataset_version="other"),
             "dataset_version mismatch"),
            ("fixture hash", lambda item: item.update(fixture_sha256="bad"),
             "fixture_sha256 mismatch"),
            ("boolean blocks", lambda item: item.update(blocks=True), "OCR blocks"),
        )
        for name, mutation, needle in cases:
            with self.subTest(field=name):
                self.assert_field_failure(mutation, needle)

    def test_missing_manifest_version_fails(self):
        bundle = self.bundle()
        cases, failures = dh.evaluate_cases(
            self.payload(self.system_bundle()), bundle, self.DESCRIPTOR)
        self.assertEqual([case["status"] for case in cases], ["FAIL", "FAIL"])
        self.assertIn("approved dataset_version", failures[0])

    def test_descriptor_flag_is_applied_except_for_ohos(self):
        args = dh.argparse.Namespace(
            transport=["android", "ios-device"], android_apk=None,
            ios_app=None, ios_sim_udid=None, ios_device_udid=None,
            ios_bundle_id="tech.kylinlab.kylin.ocr.test", ohos_hap=None,
            ohos_bundle="tech.kylinlab.kylin.ocr.test", ohos_base_hap=None,
            ohos_unittest="OpenHarmonyTestRunner", ohos_module="entry_test",
            descriptor_id="system/apple-vision")
        transports = dh.build_transports(args, dh.CommandRunner())
        self.assertEqual([t.descriptor_id for t in transports],
                         ["system/apple-vision", "system/apple-vision"])
        args.transport = ["ohos"]
        with self.assertRaises(SystemExit):
            dh.build_transports(args, dh.CommandRunner())
        args.transport = ["android"]
        args.descriptor_id = "localAi/ppocr-v6-tiny"
        with self.assertRaisesRegex(SystemExit, "must be one of"):
            dh.build_transports(args, dh.CommandRunner())

    def test_malformed_manifest_is_a_fixture_error(self):
        (self.fixtures_dir / "dataset.manifest.json").write_bytes(b"\xff\xfe")
        with self.assertRaises(dh.FixtureBundleError):
            dh.scan_fixtures(self.fixtures_dir)

    def test_non_finite_json_constants_are_rejected(self):
        raw = ('{"cases":[{"case":"alpha","status":"PASS",'
               '"blocks":1,"latency_ms":Infinity}]}')
        with self.assertRaises(dh.TransportError):
            dh._load_case_results(raw, self.bundle())


class CliTests(HarnessTestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = dh.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_list_never_installs_and_never_passes(self):
        code, out, _ = self.run_cli(
            ["--list", "--transport", "android", "--cases", "ALL",
             "--fixtures", str(self.fixtures_dir)])
        self.assertEqual(code, 0)
        self.assertIn("SKIP-with-reason", out)
        self.assertNotIn("PASS", out)

    def test_writes_report_outside_the_repo(self):
        output_dir = self.tmp / "out"
        code, out, _ = self.run_cli(
            ["--transport", "android", "--cases", "ALL",
             "--fixtures", str(self.fixtures_dir),
             "--output-dir", str(output_dir)])
        self.assertEqual(code, 0)
        self.assertIn("SKIP", out)
        report = json.loads((output_dir / "device_harness.json").read_text(encoding="utf-8"))
        self.assertEqual(report["results"][0]["status"], dh.STATUS_SKIP)
        self.assertEqual([item["name"] for item in report["fixtures"]], ["alpha", "beta"])
        self.assertEqual(list(output_dir.glob("kylin-*")), [])

    def test_system_skip_artifacts_name_descriptor_and_missing_driver(self):
        cases = (
            ("android", "system/android-auto", "--android-apk"),
            ("ios-sim", "system/apple-vision", "--ios-app"),
            ("ios-device", "system/apple-vision", "--ios-app"),
        )
        for transport, descriptor, missing_input in cases:
            with self.subTest(transport=transport):
                output_dir = self.tmp / f"system-{transport}-out"
                code, _, _ = self.run_cli(
                    ["--transport", transport, "--descriptor-id", descriptor,
                     "--cases", "ALL", "--fixtures", str(self.fixtures_dir),
                     "--output-dir", str(output_dir)])
                self.assertEqual(code, 0)
                artifact = json.loads(
                    (output_dir / f"{transport}.json").read_text(encoding="utf-8"))
                self.assertEqual(artifact["status"], dh.STATUS_SKIP)
                self.assertEqual(artifact["descriptor_id"], descriptor)
                self.assertIn(missing_input, artifact["reason"])

    def test_ohos_skip_artifact_is_reason_bearing(self):
        (self.fixtures_dir / "original.pdf").write_bytes(b"%PDF-1.4")
        output_dir = self.tmp / "ohos-out"
        code, out, _ = self.run_cli(
            ["--transport", "ohos", "--cases", "ALL",
             "--fixtures", str(self.fixtures_dir),
             "--output-dir", str(output_dir)])
        self.assertEqual(code, 0)
        self.assertIn("SKIP-with-reason: no --ohos-hap driver configured", out)
        ohos = json.loads((output_dir / "ohos.json").read_text(encoding="utf-8"))
        self.assertEqual(ohos["status"], dh.STATUS_SKIP)
        self.assertEqual(ohos["reason"], "SKIP-with-reason: no --ohos-hap driver configured")
        self.assertEqual(ohos["descriptor_id"], "system/ohos-core-vision")
        self.assertEqual(ohos["cases"], [])
        self.assertEqual(ohos["residue"], [])
        self.assertEqual(ohos["fixture_skips"], [
            {"name": "original.pdf", "reason": "pdf originals are not OCR inputs"}])
        report = json.loads((output_dir / "device_harness.json").read_text(encoding="utf-8"))
        self.assertEqual(report["results"], [ohos])
        escaped_home = json.dumps(str(Path.home()))[1:-1]
        for artifact in (output_dir / "ohos.json", output_dir / "device_harness.json"):
            text = artifact.read_text(encoding="utf-8")
            self.assertNotIn(str(Path.home()), text)
            self.assertNotIn(escaped_home, text)


class OhosDriverContractTests(HarnessTestCase):
    class RecordingRunner:
        def __init__(self, stdout=""):
            self.stdout = stdout
            self.calls = []

        def ok(self, argv, timeout=60):
            self.calls.append(list(argv))
            return self.stdout

        def run(self, argv, timeout=60):
            self.calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        def probe(self, argv, timeout=60):
            return True, ""

    def test_hypium_stream_json_is_extracted(self):
        raw = ('OHOS_REPORT_STATUS: stream=Error in case, '
               'KYLIN_DRIVER_JSON={\\"cases\\":[{\\"case\\":\\"alpha\\",'
               '\\"status\\":\\"PASS\\",\\"blocks\\":3}]}\\n'
               'OHOS_REPORT_CODE: 0\\n')
        cases = dh._read_stdout_results(raw, self.bundle())
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["case"], "alpha")
        self.assertEqual(cases[0]["blocks"], 3)

    def test_residue_ignores_hdc_missing_path_message(self):
        runner = self.RecordingRunner()
        transport = dh.HdcTransport(runner, None, "tech.kylinlab.kylin.ocr.test")
        original_run = runner.run

        def fake_run(argv, timeout=60):
            original_run(argv, timeout)
            return subprocess.CompletedProcess(
                argv, 0, stdout="ls: /data/local/tmp/x: No such file or directory", stderr="")

        runner.run = fake_run
        self.assertEqual(transport.residue(), [])

    def test_ohos_run_uses_stock_runner_and_sandbox_push(self):
        hap = self.tmp / "driver.hap"
        hap.write_bytes(b"hap")
        payload = json.dumps({"cases": [
            {"case": "alpha", "status": "PASS", "blocks": 2},
            {"case": "beta", "status": "PASS", "blocks": 2}]})
        runner = self.RecordingRunner(stdout=payload)
        transport = dh.HdcTransport(runner, hap, "tech.kylinlab.kylin.ocr.test")
        staging = self.tmp / "staging"
        with mock.patch.object(dh.time, "sleep"):
            transport.push(self.bundle(), staging)
        transport.run_cases(self.bundle())
        send_calls = [call for call in runner.calls
                      if call[:4] == ["hdc", "file", "send", "-b"]]
        self.assertTrue(send_calls)
        self.assertIn("data/storage/el2/base/haps/entry/files/alpha.jpg", send_calls[0][-1])
        aa_call = next(call for call in runner.calls
                       if call[:4] == ["hdc", "shell", "aa", "test"])
        self.assertIn("-m", aa_call)
        self.assertIn("entry_test", aa_call)
        self.assertIn("OpenHarmonyTestRunner", aa_call)
        self.assertIn("-w", aa_call)
        self.assertIn("/data/storage/el2/base/haps/entry/files", aa_call)


class LocalAiDriverContractTests(HarnessTestCase):
    DATASET_VERSION = "zhixia-7396f9a6d5ae"

    def localai_bundle(self):
        bundle = self.bundle()
        bundle.dataset_version = self.DATASET_VERSION
        return bundle

    def payload(self, bundle=None):
        bundle = bundle or self.localai_bundle()
        return [{
            "case": fixture.name,
            "status": "PASS",
            "blocks": 2,
            "text": f"{fixture.name} text",
            "latency_ms": 25,
            "descriptor_id": dh.LOCALAI_TINY_DESCRIPTOR,
            "dataset_version": self.DATASET_VERSION,
            "fixture_sha256": fixture.sha256,
        } for fixture in bundle.fixtures]

    def test_complete_metadata_is_accepted(self):
        bundle = self.localai_bundle()
        cases, failures = dh.evaluate_cases(
            self.payload(bundle), bundle, dh.LOCALAI_TINY_DESCRIPTOR)
        self.assertEqual(failures, [])
        self.assertEqual([case["status"] for case in cases], ["PASS", "PASS"])

    def test_each_required_metric_is_validated_independently(self):
        cases = (
            ("descriptor", lambda item: item.update(descriptor_id="bad"),
             "descriptor_id"),
            ("text", lambda item: item.update(text="  "), "OCR text"),
            ("latency", lambda item: item.update(latency_ms=0), "latency_ms"),
            ("nonfinite latency", lambda item: item.update(latency_ms=float("nan")),
             "finite positive latency_ms"),
            ("dataset", lambda item: item.update(dataset_version="other"),
             "dataset_version mismatch"),
            ("fixture hash", lambda item: item.update(fixture_sha256="bad"),
             "fixture_sha256 mismatch"),
            ("boolean blocks", lambda item: item.update(blocks=True), "OCR blocks"),
        )
        for name, mutation, needle in cases:
            with self.subTest(field=name):
                self.assert_field_failure(mutation, needle)

    def assert_field_failure(self, mutation, needle):
        bundle = self.localai_bundle()
        payload = self.payload(bundle)
        for item in payload:
            mutation(item)
        cases, failures = dh.evaluate_cases(payload, bundle, dh.LOCALAI_TINY_DESCRIPTOR)
        self.assertEqual(len(failures), 2)
        self.assertEqual([case["status"] for case in cases], ["FAIL", "FAIL"])
        self.assertIn(needle, failures[0])

    def test_missing_approved_dataset_version_fails(self):
        bundle = self.bundle()
        cases, failures = dh.evaluate_cases(
            self.payload(self.localai_bundle()), bundle, dh.LOCALAI_TINY_DESCRIPTOR)
        self.assertEqual([case["status"] for case in cases], ["FAIL", "FAIL"])
        self.assertIn("approved dataset_version", failures[0])

    def test_mobile_transports_default_to_the_tiny_descriptor(self):
        runner = dh.CommandRunner(exec_fn=lambda argv, timeout: None)
        apk = self.tmp / "driver.apk"
        apk.write_bytes(b"apk")
        app = self.tmp / "Driver.app"
        app.mkdir()
        transports = [
            dh.AdbTransport(runner, apk),
            dh.SimctlTransport(runner, app, None, "tech.kylinlab.kylin.ocr.test"),
            dh.DevicectlTransport(runner, app, None, "tech.kylinlab.kylin.ocr.test"),
        ]
        self.assertEqual(
            [transport.descriptor_id for transport in transports],
            [dh.LOCALAI_TINY_DESCRIPTOR] * 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
