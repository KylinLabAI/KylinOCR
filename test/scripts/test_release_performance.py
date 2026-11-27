#!/usr/bin/env python3
"""TODO-022 contract tests for the manual release performance runner.

Run directly (`python3 test/scripts/test_release_performance.py`) or through
`scripts/build.py test`, which discovers every `test_*.py` in this folder.
All runtime artifacts stay in the system temp folder.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import platform
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "test" / "runners" / "release_performance.py"


def _load():
    spec = importlib.util.spec_from_file_location("release_performance", RUNNER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rp = _load()


def probe_result(stdout="", stderr="", returncode=0):
    """A compiler-probe stub: no real toolchain may be needed by the suite."""
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def descriptor(descriptor_id, *, available=True, type_=None, vendor=""):
    type_ = type_ or descriptor_id.split("/", 1)[0]
    return {
        "id": descriptor_id, "type": type_,
        "implementation": descriptor_id.split("/", 1)[1],
        "display_name": descriptor_id, "platforms": 0,
        "available": int(available), "skip_reason": "" if available else "SKIP-with-reason: no model",
        "payload_bytes": 1024,
        "capabilities": {"vendor_model_id": vendor, "is_offline": type_ != "cloud"},
    }


class FakeEngine:
    def __init__(self, calls):
        self.calls = calls
        self.closed = False

    def recognize(self, rgb, width, height):
        self.calls.append((len(rgb), width, height))
        return [], SimpleNamespace(usage_tokens=2)

    def close(self):
        self.closed = True


class ReleasePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kylin-perf-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fixtures = []
        for name in ("a", "b", "c"):
            path = self.root / f"{name}.rgb"
            path.write_bytes((1).to_bytes(4, "little") + (1).to_bytes(4, "little")
                             + b"\xff\x00\x00")
            self.fixtures.append({"name": name, "path": str(path), "sha256": "f" * 64})
        self.dataset_loader = lambda _path: {
            "path": str(self.root / "dataset.manifest.json"),
            "manifest_digest": "d" * 64, "dataset_version": "ds-1",
            "engine_version": "producer-1", "source": "ocr_label",
            "approval": {"approved": 3, "total": 3, "state": "approved"},
            "fixtures": self.fixtures, "fixture_hash": "h" * 64,
        }
        self.calls = []
        self.catalog = lambda: [
            descriptor("system/apple-vision"),
            descriptor("localAi/ppocr-v4", vendor="ppocr-v4"),
            descriptor("localAi/ppocr-missing", available=False),
            descriptor("cloud/deepseek", type_="cloud", vendor="deepseek-v1"),
        ]
        env = {"KYLIN_CORE_VERSION": "0.1.0", "KYLIN_TOOLCHAIN": "clang-16",
               "KYLIN_DEVICE": "host/darwin/arm64", "KYLIN_SCORE_DIR": str(self.root)}
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _engine_factory(self, desc, policy):
        if desc["type"] == "cloud" and not (policy["flags"] & 1):
            self.fail("cloud engine must not be created without --allow-cloud")
        return FakeEngine(self.calls)

    @staticmethod
    def _loader(_path):
        return b"\xff\x00\x00", 1, 1

    def _run(self, *, allow_cloud=False, allow_devices=False, confirm=True,
             prior=None, **extra):
        kwargs = dict(
            release="v0.1.0", dataset_manifest=self.root / "dataset.manifest.json",
            output=self.root / "out", prior=prior or (self.root / "missing.json"),
            allow_cloud=allow_cloud, allow_devices=allow_devices,
            confirm_manual=confirm, catalog_fn=self.catalog,
            engine_factory=self._engine_factory, image_loader=self._loader,
            dataset_loader=self.dataset_loader,
            generated_at="2026-11-18T00:00:00+00:00", trace_id="t" * 32)
        kwargs.update(extra)
        return rp.run(**kwargs)

    def test_confirmation_and_required_arguments_fail_before_engines(self):
        with self.assertRaises(rp.ReportError) as caught:
            self._run(confirm=False)
        self.assertIn("--confirm-manual", str(caught.exception))
        self.assertEqual(self.calls, [], "no engine may be created on a failed gate")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                rp.main(["--release", "v0.1.0"],
                        catalog_fn=self.catalog, engine_factory=self._engine_factory,
                        image_loader=self._loader, dataset_loader=self.dataset_loader)

    def test_required_env_pin_is_fail_closed(self):
        with mock.patch.dict(os.environ, {"KYLIN_CORE_VERSION": ""}):
            with self.assertRaises(rp.ReportError) as caught:
                self._run()
        self.assertIn("KYLIN_CORE_VERSION", str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_auto_derives_unset_pins_and_records_sources(self):
        fake_staged = self.root / "stage" / "lib"
        fake_staged.mkdir(parents=True)
        (fake_staged / f"libkylin_ocr_facade{'.dylib' if platform.system() == 'Darwin' else '.so'}").write_bytes(b"")
        real_run = rp.subprocess.run

        def probe_stub(argv, *args, **kwargs):
            if argv == ["stub-cc", "--version"]:
                return probe_result(stdout="stub compiler 1.0")
            return real_run(argv, *args, **kwargs)

        with mock.patch.dict(os.environ, {"KYLIN_CORE_VERSION": "",
                                          "KYLIN_TOOLCHAIN": "",
                                          "KYLIN_DEVICE": "",
                                          "KYLIN_OCR_LIB_DIR": "",
                                          "CC": "stub-cc"}):
            with mock.patch.object(rp, "_staged_lib_dir", return_value=fake_staged):
                with mock.patch.object(rp.subprocess, "run", side_effect=probe_stub):
                    report = self._run(auto=True)
        self.assertEqual(report["pins"]["core"], "0.1.0")
        self.assertEqual(report["pins"]["device"],
                         f"host/{platform.system().lower()}/{rp._host_arch()}")
        sources = report["pin_sources"]
        self.assertEqual(sources["KYLIN_CORE_VERSION"], "repo:VERSION")
        self.assertEqual(sources["KYLIN_TOOLCHAIN"], "host:compiler")
        self.assertEqual(sources["KYLIN_DEVICE"], "host:platform")
        self.assertEqual(sources["KYLIN_OCR_LIB_DIR"], "auto:staged")

    def test_auto_configure_does_not_mutate_process_env(self):
        fake_staged = self.root / "stage" / "lib"
        fake_staged.mkdir(parents=True)
        (fake_staged / f"libkylin_ocr_facade{'.dylib' if platform.system() == 'Darwin' else '.so'}").write_bytes(b"")
        with mock.patch.dict(os.environ, {"KYLIN_CORE_VERSION": "",
                                          "KYLIN_TOOLCHAIN": "",
                                          "KYLIN_DEVICE": "",
                                          "KYLIN_OCR_LIB_DIR": ""}):
            with mock.patch.object(rp, "_staged_lib_dir", return_value=fake_staged):
                with mock.patch.object(rp, "_local_toolchain",
                                       return_value="stub compiler 1.0"):
                    overrides, sources = rp.auto_configure()
                self.assertEqual(overrides["KYLIN_CORE_VERSION"], "0.1.0")
                self.assertEqual(os.environ["KYLIN_CORE_VERSION"], "",
                                 "auto_configure must not leak derived pins into os.environ")
                self.assertEqual(sources["KYLIN_CORE_VERSION"], "repo:VERSION")

    def test_local_toolchain_rejects_failed_probe(self):
        with mock.patch.dict(os.environ, {"CC": "/usr/bin/fake-cc"}):
            with mock.patch.object(rp.subprocess, "run",
                                   return_value=SimpleNamespace(
                                       returncode=1, stdout="error: bad flag",
                                       stderr="")):
                with self.assertRaises(rp.ReportError):
                    rp._local_toolchain()

    def test_local_toolchain_msvc_banner_with_nonzero_exit(self):
        banner = "Microsoft (R) C/C++ Optimizing Compiler Version 19.4x for x64"
        with mock.patch.dict(os.environ, {"CC": "cl.exe"}):
            with mock.patch.object(rp.subprocess, "run",
                                   return_value=probe_result(
                                       returncode=1, stdout="usage: cl.exe",
                                       stderr=banner)) as probe:
                self.assertIn("Microsoft (R)", rp._local_toolchain())
        self.assertEqual(probe.call_args.args[0], ["cl.exe"],
                         "cl must be probed without --version")

    def test_windows_toolchain_falls_back_from_cl_to_clang(self):
        with mock.patch.dict(os.environ, {"CC": ""}):
            with mock.patch.object(rp.platform, "system", return_value="Windows"):
                with mock.patch.object(rp.shutil, "which",
                                       side_effect=lambda name: (
                                           "/tools/clang.cmd" if name == "clang" else None)):
                    with mock.patch.object(rp.subprocess, "run",
                                           return_value=probe_result(
                                               stdout="clang version 16.0.0")) as probe:
                        value = rp._local_toolchain()
        self.assertEqual(value, "clang version 16.0.0")
        self.assertEqual(probe.call_args.args[0],
                         ["/tools/clang.cmd", "--version"])

    def test_windows_toolchain_falls_back_to_gcc(self):
        with mock.patch.dict(os.environ, {"CC": ""}):
            with mock.patch.object(rp.platform, "system", return_value="Windows"):
                with mock.patch.object(rp.shutil, "which",
                                       side_effect=lambda name: (
                                           "/tools/gcc.exe" if name == "gcc" else None)):
                    with mock.patch.object(rp.subprocess, "run",
                                           return_value=probe_result(
                                               stdout="gcc (GCC) 16.2.0")) as probe:
                        value = rp._local_toolchain()
        self.assertEqual(value, "gcc (GCC) 16.2.0")
        self.assertEqual(probe.call_args.args[0],
                         ["/tools/gcc.exe", "--version"])

    def test_auto_without_lib_does_not_build_unless_requested(self):
        with mock.patch.dict(os.environ, {"KYLIN_CORE_VERSION": "",
                                          "KYLIN_TOOLCHAIN": "",
                                          "KYLIN_DEVICE": "",
                                          "KYLIN_OCR_LIB_DIR": ""}):
            with mock.patch.object(rp, "_staged_lib_dir",
                                   return_value=self.root / "missing"):
                with mock.patch.object(rp, "_installed_wrapper_lib_dir",
                                       return_value=None):
                    with mock.patch.object(rp, "_local_toolchain",
                                           return_value="stub compiler 1.0"):
                        with self.assertRaises(rp.ReportError) as caught:
                            self._run(auto=True)
        self.assertIn("--auto-build", str(caught.exception))

    def test_dynamic_enumeration_uses_descriptor_ids_and_skip_reasons(self):
        report = self._run()
        rows = {row["id"]: row for row in report["descriptors"]}
        self.assertEqual(set(rows), {
            "system/apple-vision", "localAi/ppocr-v4",
            "localAi/ppocr-missing", "cloud/deepseek"})
        self.assertEqual(rows["localAi/ppocr-missing"]["status"], "SKIP")
        self.assertIn("SKIP-with-reason", rows["localAi/ppocr-missing"]["skip_reason"])
        self.assertEqual(rows["cloud/deepseek"]["status"], "SKIP")
        self.assertIn("--allow-cloud", rows["cloud/deepseek"]["skip_reason"])
        for label in ("default", "v6Small", "deepseek"):
            self.assertNotIn(label, [row["id"] for row in report["descriptors"]])
        self.assertTrue(all("policy" in row for row in report["descriptors"]))

    def test_new_descriptor_appears_without_editing_the_runner(self):
        self.catalog = lambda: [
            descriptor("system/apple-vision"),
            descriptor("localAi/newly-registered"),
        ]
        report = self._run()
        self.assertEqual({row["id"] for row in report["descriptors"]},
                         {"system/apple-vision", "localAi/newly-registered"})

    def test_cloud_opt_in_is_independent(self):
        report = self._run(allow_cloud=True)
        cloud = next(row for row in report["descriptors"]
                     if row["id"] == "cloud/deepseek")
        self.assertEqual(cloud["status"], "PASS")
        self.assertEqual(cloud["policy"]["flags"], 1)
        self.assertEqual(cloud["resource"]["server_side"],
                         rp.na("server side not measured"))

    def test_shared_workload_and_five_measured_passes(self):
        report = self._run()
        for row in report["descriptors"]:
            if row["status"] != "PASS":
                continue
            latency = row["latency"]
            self.assertEqual(len(latency["passes"]), 5)
            self.assertEqual([p["pass"] for p in latency["passes"]], [1, 2, 3, 4, 5])
            self.assertEqual(len(latency["per_image_ms"]), 15)
            self.assertIsInstance(latency["p50_ms"], (int, float))
            self.assertIsInstance(latency["p95_ms"], (int, float))
            self.assertEqual(latency["passes"][0]["samples_ms"][0],
                             latency["per_image_ms"][0])
        self.assertEqual(report["fixtures"]["fixture_hash"], "h" * 64)
        self.assertEqual(report["policy"]["warmup_passes"], 1)
        self.assertEqual(report["policy"]["measured_passes"], 5)
        self.assertEqual(len(self.calls), 2 * (1 + 5) * 3,
                         "two executed descriptors × (one warm-up + five passes) × three fixtures")

    def test_engine_creation_is_separate_and_unmeasured_values_are_na(self):
        report = self._run()
        row = next(row for row in report["descriptors"]
                   if row["id"] == "localAi/ppocr-v4")
        self.assertIsInstance(row["resource"]["engine_creation_seconds"], (int, float))
        self.assertNotIn("engine_creation_seconds", row["latency"])
        self.assertEqual(row["resource"]["staged_asset_bytes"],
                         rp.na("no staged asset size in release manifest"))
        self.assertEqual(row["accuracy"]["raw"], rp.na("no approved score"))

    def test_accuracy_uses_summary_raw_only(self):
        score = self.root / "localAi--ppocr-v4.json"
        score.write_text(json.dumps({
            "summary": {"raw": {"cer": 0.05, "wer": 0.07},
                        "normalized": {"cer": 0.01}},
        }), encoding="utf-8")
        report = self._run()
        row = next(row for row in report["descriptors"]
                   if row["id"] == "localAi/ppocr-v4")
        self.assertEqual(row["accuracy"]["raw"]["cer"], 0.05)
        self.assertNotIn("normalized", json.dumps(row["accuracy"]))

    def test_cloud_cost_and_token_metadata_are_recorded_without_secrets(self):
        score = self.root / "cloud--deepseek.json"
        score.write_text(json.dumps({
            "summary": {"raw": {"cer": 0.1}},
            "usage": {"tokens": 42}, "cost": {"usd": 0.02},
        }), encoding="utf-8")
        report = self._run(allow_cloud=True)
        row = next(row for row in report["descriptors"]
                   if row["id"] == "cloud/deepseek")
        self.assertEqual(row["usage"]["tokens"], 42)
        self.assertEqual(row["usage"]["cost"], {"usd": 0.02})
        rp.assert_no_secrets(report)

    def test_credential_like_score_field_is_rejected(self):
        score = self.root / "cloud--deepseek.json"
        score.write_text(json.dumps({
            "summary": {"raw": {"cer": 0.1}}, "cost": {"api_key": "sk-abcdefgh1234"},
        }), encoding="utf-8")
        with self.assertRaises(rp.ReportError):
            self._run()

    def test_engine_failure_is_a_visible_fail_row(self):
        def failing_factory(_desc, _policy):
            raise RuntimeError("engine could not start")

        report = self._run(engine_factory=failing_factory)
        rows = [row for row in report["descriptors"] if row["status"] != "SKIP"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["status"], "FAIL")
            self.assertIn("RuntimeError", row["error"])
        self.assertIn("Failed descriptors",
                      (self.root / "out" / "release-performance.md").read_text(
                          encoding="utf-8"))

    def test_macos_system_engine_is_not_device_gated(self):
        system = descriptor("system/apple-vision")
        system["platforms"] = 0b11  # registered for both iOS and macOS
        self.catalog = lambda: [system]
        with mock.patch.object(rp, "host_platform_bit", return_value=0b10):
            report = self._run()
        self.assertEqual(report["descriptors"][0]["status"], "PASS")

    def test_report_schema_and_output_files(self):
        report = self._run()
        for field in ("schema_version", "release", "git_sha", "generated_at",
                      "pins", "pin_sources", "fixtures", "policy", "descriptors",
                      "comparison", "recommendation"):
            self.assertIn(field, report)
        self.assertEqual(report["schema_version"], "1.0")
        self.assertEqual(report["pin_sources"], {})
        json_path = self.root / "out" / "release-performance.json"
        md_path = self.root / "out" / "release-performance.md"
        self.assertTrue(json_path.is_file())
        self.assertTrue(md_path.is_file())
        text = md_path.read_text(encoding="utf-8")
        self.assertIn("SKIP", text)
        self.assertIn("not comparable", text)
        official = self.root / "in-repo" / "reports" / "performance"
        with mock.patch.object(rp, "SDK_ROOT", self.root):
            rp.write_report(report, official)
        self.assertTrue((official / "release-performance.json").is_file())

    def test_windows_peak_rss_sampler_result_is_measured(self):
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.object(rp, "_windows_peak_rss_bytes",
                                   return_value=9 * 1024 * 1024):
                report = self._run()
        rows = [row for row in report["descriptors"] if row["status"] == "PASS"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["resource"]["peak_rss_bytes"], 9 * 1024 * 1024)

    def test_windows_peak_rss_failure_carries_a_reason_never_zero(self):
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.object(rp, "_windows_peak_rss_bytes",
                                   side_effect=rp.ReportError(
                                       "Windows peak-RSS sampler unavailable: access denied")):
                report = self._run()
        rows = [row for row in report["descriptors"] if row["status"] == "PASS"]
        self.assertTrue(rows)
        for row in rows:
            value = row["resource"]["peak_rss_bytes"]
            self.assertTrue(value.startswith("n/a ("))
            self.assertIn("access denied", value)


class OrtPreloadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylin-ort-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_posix_keeps_existing_behaviour(self):
        with mock.patch.object(rp.platform, "system", return_value="Darwin"):
            with mock.patch.dict(os.environ, {rp.ORT_LIBDIR_ENV: str(self.root / "missing")}):
                rp.preload_ort_runtime()

    def test_set_but_missing_dll_fails_closed(self):
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.dict(os.environ, {rp.ORT_LIBDIR_ENV: str(self.root / "missing")}):
                with self.assertRaises(rp.ReportError) as caught:
                    rp.preload_ort_runtime()
        self.assertIn(rp.ORT_LIBDIR_ENV, str(caught.exception))

    @unittest.skipUnless(sys.platform.startswith("win"),
                         "ctypes.WinDLL and add_dll_directory are Windows-only")
    def test_pinned_dll_is_loaded_by_absolute_path(self):
        dll = self.root / "onnxruntime.dll"
        dll.write_bytes(b"stub")
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.dict(os.environ, {rp.ORT_LIBDIR_ENV: "",
                                              rp.ORT_LIBDIR_ALIAS: str(self.root)}):
                with mock.patch.object(rp.os, "add_dll_directory") as add_dir:
                    with mock.patch("ctypes.WinDLL") as win_dll:
                        rp.preload_ort_runtime("t" * 32)
        add_dir.assert_called_once_with(str(self.root.resolve()))
        win_dll.assert_called_once_with(str(dll.resolve()))

    def test_missing_pinned_default_fails_closed(self):
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.dict(os.environ, {rp.ORT_LIBDIR_ENV: "",
                                              rp.ORT_LIBDIR_ALIAS: ""}):
                with mock.patch.object(rp, "ORT_LIBDIR_DEFAULT",
                                       self.root / "missing"):
                    with self.assertRaises(rp.ReportError) as caught:
                        rp.preload_ort_runtime()
        self.assertIn(rp.ORT_VERSION, str(caught.exception))
        self.assertIn(rp.ORT_LIBDIR_ENV, str(caught.exception))

    @unittest.skipUnless(sys.platform.startswith("win"),
                         "ctypes.WinDLL and add_dll_directory are Windows-only")
    def test_windows_default_pin_and_explicit_override(self):
        self.assertEqual(rp.ORT_VERSION, "1.28.0")
        default = self.root / "default"
        explicit = self.root / "explicit"
        default.mkdir()
        explicit.mkdir()
        (default / "onnxruntime.dll").write_bytes(b"stub")
        (explicit / "onnxruntime.dll").write_bytes(b"stub")
        with mock.patch.object(rp.platform, "system", return_value="Windows"):
            with mock.patch.object(rp, "ORT_LIBDIR_DEFAULT", default):
                with mock.patch.object(rp.os, "add_dll_directory"):
                    with mock.patch("ctypes.WinDLL") as win_dll:
                        with mock.patch.dict(os.environ,
                                             {rp.ORT_LIBDIR_ENV: "",
                                              rp.ORT_LIBDIR_ALIAS: ""}):
                            rp.preload_ort_runtime()
                        win_dll.assert_called_once_with(
                            str((default / "onnxruntime.dll").resolve()))
                        win_dll.reset_mock()
                        with mock.patch.dict(os.environ,
                                             {rp.ORT_LIBDIR_ENV: str(explicit),
                                              rp.ORT_LIBDIR_ALIAS: ""}):
                            rp.preload_ort_runtime()
                        win_dll.assert_called_once_with(
                            str((explicit / "onnxruntime.dll").resolve()))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kylin-compare-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pins = {"sdk": "0.1.0", "core": "0.1.0", "model": "ds-1",
                     "vendor": {}, "platform": {"os": "darwin", "arch": "arm64"},
                     "device": "host", "toolchain": "clang-16"}
        self.current = [{
            "id": "system/a", "status": "PASS", "latency": {"p95_ms": 100.0},
            "accuracy": {"raw": {"cer": 0.10}},
        }]

    def _prior(self, *, p95=100.0, cer=0.10, pins=None, fixture="h" * 64):
        return {"schema_version": "1.0", "release": "v0.0.9",
                "pins": pins or self.pins,
                "fixtures": {"fixture_hash": fixture},
                "descriptors": [{"id": "system/a", "latency": {"p95_ms": p95},
                                 "accuracy": {"raw": {"cer": cer}}}]}

    def _compare(self, prior, current=None):
        path = self.root / "prior.json"
        path.write_text(json.dumps(prior), encoding="utf-8")
        return rp.compare(current or self.current, path, self.pins, "h" * 64)

    def test_regression_and_improvement_thresholds(self):
        # Current p95 is 100 ms: a lower prior means the current run regressed.
        self.assertEqual(self._compare(self._prior(p95=80.0))["rows"][0]["trend"],
                         "regressed")
        self.assertEqual(self._compare(self._prior(p95=130.0))["rows"][0]["trend"],
                         "improved")
        self.assertEqual(self._compare(self._prior(p95=100.0))["rows"][0]["trend"],
                         "stable")
        self.assertEqual(self._compare(self._prior(cer=0.20))["rows"][0]["trend"],
                         "improved")
        self.assertEqual(self._compare(self._prior(cer=0.05))["rows"][0]["trend"],
                         "regressed")

    def test_pins_or_fixture_hash_drift_is_not_comparable(self):
        changed = dict(self.pins, core="0.2.0")
        result = self._compare(self._prior(pins=changed))
        self.assertEqual(result["rows"][0]["trend"], "not comparable")
        self.assertIn("core", result["rows"][0]["reason"])
        result = self._compare(self._prior(fixture="other"))
        self.assertEqual(result["rows"][0]["trend"], "not comparable")

    def test_missing_or_invalid_prior_is_a_baseline(self):
        result = rp.compare(self.current, self.root / "missing.json", self.pins, "h" * 64)
        self.assertTrue(result["baseline"])
        self.assertEqual(result["rows"][0]["trend"], "not comparable")
        path = self.root / "invalid.json"
        path.write_text("{}", encoding="utf-8")
        result = rp.compare(self.current, path, self.pins, "h" * 64)
        self.assertTrue(result["baseline"])
        advice = rp.recommendation(result)
        self.assertFalse(advice["needed"])

    def test_unmeasured_accuracy_does_not_crash_a_valid_comparison(self):
        current = [dict(self.current[0], accuracy={"raw": rp.na("no approved score")})]
        result = self._compare(self._prior(), current)
        self.assertFalse(result["baseline"])
        self.assertEqual(result["rows"][0]["trend"], "not comparable")

    def test_recommendation_names_regressed_descriptors(self):
        prior = self._prior(p95=80.0)
        comparison = self._compare(prior)
        advice = rp.recommendation(comparison)
        self.assertTrue(advice["needed"])
        self.assertEqual(advice["affected_descriptor_ids"], ["system/a"])

    def test_first_and_second_host_prior_argv_shapes_are_locked(self):
        first_host_path = self.root / "missing-first-host.json"
        self.assertFalse(first_host_path.exists(),
                         "first host must pass a nonexistent prior path")
        baseline = rp.compare(self.current, first_host_path, self.pins, "h" * 64)
        self.assertTrue(baseline["baseline"])
        self.assertTrue(all(row["trend"] == "not comparable"
                            for row in baseline["rows"]))

        archived = self.root / "first-host-release-performance.json"
        archived.write_text(json.dumps(self._prior()), encoding="utf-8")
        second_host_pins = dict(
            self.pins, platform={"os": "windows", "arch": "x64"},
            device="host/windows/x64", toolchain="MSVC 19.4x")
        second = rp.compare(self.current, archived, second_host_pins, "h" * 64)
        self.assertFalse(second["baseline"])
        self.assertEqual(second["prior_path"], str(archived))
        for row in second["rows"]:
            self.assertEqual(row["trend"], "not comparable")
            for key in ("platform", "device", "toolchain"):
                self.assertIn(key, row["reason"])

    def test_main_parses_both_prior_report_argv_shapes(self):
        archived = self.root / "archived-first-host.json"
        archived.write_text("{}", encoding="utf-8")
        for path in (self.root / "missing-first-host.json", archived):
            with mock.patch.object(rp, "run", return_value={}) as run_mock:
                code = rp.main([
                    "--release", "v0.1.0",
                    "--dataset-manifest", str(self.root / "dataset.json"),
                    "--output", str(self.root / "out"),
                    "--prior-report", str(path), "--confirm-manual"])
            self.assertEqual(code, 0)
            self.assertEqual(run_mock.call_args.kwargs["prior"], path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
