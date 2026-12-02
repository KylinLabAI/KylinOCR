#!/usr/bin/env python3
"""Regression tests for `test/runners/selection_loop.py` (RW-11).

The loop is the only automation allowed to turn benchmark reports into a
selection alert, so the tests pin the honesty rules: an incomplete pin set or a
changed fixture/version is a new baseline (never a regression), a dimension that
is `n/a (<reason>)` is never compared, a provisional policy cannot enable an
unmeasured channel, a cost above the ceiling halts the live lane, and a stale
store is a cadence alert.

    python3 test/scripts/test_selection_loop.py
"""

import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = SDK_ROOT / "test" / "runners" / "selection_loop.py"
SHIPPED_POLICY = SDK_ROOT / "wrappers" / "dart" / "config" / "selection_policy.json"

SPEC = importlib.util.spec_from_file_location("selection_loop", MODULE_PATH)
sl = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = sl
SPEC.loader.exec_module(sl)

FIXED_AT = "2026-11-07T00:00:00+00:00"
NOW = sl._time(FIXED_AT, "test time")
CASE_SET = "c" * 64
IMAGE = "b" * 64


def make_report(run_id="run-1", *, generated_at=FIXED_AT,
                trigger="local-manual", cer=0.10, p95=100.0, cost=None,
                dataset_version="ds-1", case_set_sha256=CASE_SET,
                sdk="0.1.0", engine="4.0.0", missing=None, channel="localAi",
                tier="ppocr-v6-small", capabilities=None):
    quality = {"profile": "raw"}
    if cer is not None:
        quality["cer"] = cer
    if cost is not None:
        quality[sl.COST_KEY] = cost
    if len(quality) == 1:
        quality = sl.na("no approved score")
    latency = ({"p50_ms": p95, "p95_ms": p95} if p95 is not None
               else {"p50_ms": sl.na("no PASS latency samples"),
                     "p95_ms": sl.na("no PASS latency samples")})
    aggregate = {"lane": "host", "channel": channel, "tier_or_vendor": tier,
                 "cases": 1, "pass": 1, "fail": 0, "skip": 0,
                 "latency": latency, "quality": quality,
                 "score_source": "score.json"}
    pins = {
        "sdk_version": sdk, "git_sha": "a" * 40,
        "platform": {"os": "windows", "arch": "x64"},
        "device": {"kind": "host", "id": ""},
        "engine": engine if isinstance(engine, dict) else {"det": engine},
        "models": {}, "vendors": {}, "extra": {},
        "missing": list(missing or ()),
    }
    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "timestamp": generated_at,
        "generated_at": generated_at,
        "trigger": trigger,
        "operator": "tester",
        "content_hash": "h" * 64,
        "sdk_version": sdk,
        "git_sha": "a" * 40,
        "engine_versions": pins["engine"],
        "platform": pins["platform"],
        "device": pins["device"],
        "case_set": {"id": "benchmark", "sha256": case_set_sha256,
                     "fixtures": []},
        "case_set_id": "benchmark",
        "case_set_sha256": case_set_sha256,
        "pins": pins,
        "dataset": {"dataset_version": dataset_version,
                    "engine_version": "4.0.0", "image_count": 1,
                    "approved_count": 1,
                    "coverage": {"covered": 1, "selected": 1},
                    "warnings": []},
        "policy": {"policy_version": "2026-11-07.1", "status": "loaded"},
        "selection_policy_version": "2026-11-07.1",
        "lanes": [{"lane": "host", "source": "conformance", "status": "PASS",
                   "pass": 1, "fail": 0, "skip": 0},
                  {"lane": "on-device", "source": "device-harness",
                   "status": "SKIP", "pass": 0, "fail": 0, "skip": 0}],
        "results": [{
            "lane": "host", "case_id": f"{channel}/{tier}/a",
            "channel": channel, "channel_id": channel,
            "tier_or_vendor": tier, "case": "a", "image_sha256": IMAGE,
            "status": "PASS", "reason": "", "blocks": 1, "latency_ms": p95,
            "orientation": None, "gt_source": "dataset",
            "dataset_version": dataset_version, "provider_id": None,
            "vendor_model_id": None, "capabilities": capabilities or {},
            "metrics": {}, "error": None,
        }],
        "aggregates": {f"host|{channel}|{tier}": aggregate},
        "comparison": {"rows": []},
        "on_device_medical": {"comparable_with_synthetic": False, "rows": []},
        "on_device_other": [],
        "legend": {},
    }


def shipped_policy() -> dict:
    return sl.load_policy(SHIPPED_POLICY)


def run_loop(latest, baseline=None, *, policy=None, reports=None, now=NOW,
             skipped=None):
    return sl.build_loop(latest=latest, baseline=baseline,
                         policy=policy or shipped_policy(),
                         reports=reports if reports is not None
                         else [item for item in (baseline, latest) if item],
                         now=now, skipped=skipped)


def codes(report: dict) -> set[str]:
    return {alert["code"] for alert in report["alerts"]}


class PolicyTests(unittest.TestCase):
    def test_shipped_policy_is_the_approved_record(self):
        policy = shipped_policy()
        self.assertEqual(policy["policy_version"], "2026-12-02.1")
        self.assertEqual(policy["status"], "approved")
        self.assertEqual(policy["effective_date"], "2026-12-02")
        by_name = {profile["profile"]: profile for profile in policy["profiles"]}
        expected = {
            "offline-medical": ("localAi", "ppocr-v6-small"),
            "complex-table-formula": ("localAi", "ppocr-v6-small"),
            "low-end-device": ("localAi", "ppocr-v6-tiny"),
            "cost-sensitive-batch": ("localAi", "ppocr-v6-tiny"),
        }
        for name, (channel, tier) in expected.items():
            profile = by_name[name]
            self.assertEqual(profile["status"], "approved")
            self.assertEqual(profile["selected"]["channel_id"], channel)
            self.assertEqual(profile["selected"]["tier"], tier)

    def test_shipped_policy_pins_the_record_values(self):
        policy = shipped_policy()
        self.assertEqual(policy["thresholds"], {
            "accuracy_cer_regression_abs": 0.01,
            "latency_p95_regression_pct": 20.0,
            "cost_regression_pct": 20.0})
        self.assertEqual(policy["cost_ceiling_usd_per_1k_images"], 5.0)
        self.assertEqual(policy["cadence"], {"trigger": "local-manual",
                                             "max_age_days": 30,
                                             "reminder_days": 7})
        self.assertEqual(policy["rollback"]["default_config"],
                         "preferred: system, fallback: []")

    def test_provisional_profile_cannot_enable_localai(self):
        policy = copy.deepcopy(shipped_policy())
        policy["status"] = "provisional"
        policy["profiles"][0]["selected"] = {"channel_id": "localAi",
                                             "tier": "ppocr-v6-small"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "provisional"):
                sl.load_policy(path)

    def test_approved_policy_may_select_a_tier(self):
        policy = copy.deepcopy(shipped_policy())
        policy["status"] = "approved"
        policy["profiles"][0]["status"] = "approved"
        policy["profiles"][0]["selected"] = {"channel_id": "localAi",
                                             "tier": "ppocr-v6-small"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            self.assertEqual(sl.load_policy(path)["status"], "approved")

    def test_missing_threshold_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        del policy["thresholds"]["accuracy_cer_regression_abs"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "accuracy_cer"):
                sl.load_policy(path)

    def test_unknown_channel_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["profiles"][0]["selected"]["channel_id"] = "magic"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "unknown channel"):
                sl.load_policy(path)

    def test_undocumented_cadence_trigger_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["cadence"]["trigger"] = "nightly"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "cadence.trigger"):
                sl.load_policy(path)

    def test_ci_mock_cadence_trigger_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["cadence"]["trigger"] = "ci-mock"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "local-manual"):
                sl.load_policy(path)

    def test_provisional_policy_cannot_enable_even_if_profile_is_approved(self):
        policy = copy.deepcopy(shipped_policy())
        policy["status"] = "provisional"
        policy["profiles"][0]["status"] = "approved"
        policy["profiles"][0]["selected"] = {"channel_id": "localAi",
                                             "tier": "ppocr-v6-small"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "policy is provisional"):
                sl.load_policy(path)

    def test_unknown_tier_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["status"] = "approved"
        policy["profiles"][0]["status"] = "approved"
        policy["profiles"][0]["selected"] = {"channel_id": "localAi",
                                             "tier": "v6_small"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "unknown localAi tier"):
                sl.load_policy(path)

    def test_missing_rollback_trigger_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        del policy["rollback"]["trigger"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "rollback.trigger"):
                sl.load_policy(path)

    def test_non_positive_threshold_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["thresholds"]["latency_p95_regression_pct"] = 0
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(sl.LoopError, "latency_p95"):
                sl.load_policy(path)

    def test_policy_with_a_secret_is_rejected(self):
        policy = copy.deepcopy(shipped_policy())
        policy["owner"] = "sk-abcdefgh12345678"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaises(sl.ReportError):
                sl.load_policy(path)


class ClassificationTests(unittest.TestCase):
    def test_first_report_establishes_a_baseline_without_regression(self):
        latest = make_report("run-1", cer=0.25)
        report = run_loop(latest)
        self.assertEqual(report["classification"], "first-report")
        self.assertFalse(report["comparable"])
        self.assertEqual(codes(report), set())
        self.assertEqual(report["profiles"][0]["status"], "no-baseline")

    def test_comparable_within_threshold_has_no_alerts(self):
        baseline = make_report("run-1", cer=0.10, p95=100, cost=1.0)
        latest = make_report("run-2", cer=0.105, p95=110, cost=1.10,
                             generated_at="2026-11-07T01:00:00+00:00")
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "comparable")
        self.assertTrue(report["comparable"])
        self.assertEqual(codes(report), set())
        self.assertEqual(report["profiles"][0]["status"], "compared")

    def test_fixture_change_is_a_new_baseline(self):
        baseline = make_report("run-1", cer=0.10)
        latest = make_report("run-2", cer=0.30, case_set_sha256="d" * 64)
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "new-baseline")
        self.assertIn("case_set_sha256", report["differences"])
        self.assertNotIn("accuracy-regression", codes(report))
        self.assertEqual(report["profiles"][0]["status"], "not-compared")

    def test_dataset_change_is_a_new_baseline(self):
        baseline = make_report("run-1", dataset_version="ds-1")
        latest = make_report("run-2", dataset_version="ds-2")
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "new-baseline")
        self.assertIn("dataset_version", report["differences"])

    def test_engine_change_is_a_new_baseline(self):
        baseline = make_report("run-1", engine={"det": "4.0.0"})
        latest = make_report("run-2", engine={"det": "4.1.0"})
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "new-baseline")
        self.assertIn("engine", report["differences"])

    def test_git_sha_alone_keeps_comparability(self):
        baseline = make_report("run-1")
        latest = make_report("run-2")
        latest["git_sha"] = "b" * 40
        latest["pins"]["git_sha"] = "b" * 40
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "comparable")

    def test_unpinned_report_is_not_comparable(self):
        baseline = make_report("run-1")
        latest = make_report("run-2")
        latest["pins"]["missing"] = ["sdk_version"]
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "unpinned")
        self.assertFalse(report["comparable"])
        self.assertIn("missing pins", report["differences"][0])

    def test_ci_mock_report_is_never_compared_or_alerted(self):
        baseline = make_report("run-1", cer=0.10, cost=1.0)
        latest = make_report("run-2", cer=0.40, cost=9.0, trigger="ci-mock")
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "non-decision-grade")
        self.assertFalse(report["comparable"])
        self.assertNotIn("accuracy-regression", codes(report))
        self.assertNotIn("cost-ceiling", codes(report))
        self.assertFalse(report["halt_live_lane"])
        self.assertEqual(report["profiles"][0]["status"], "not-decision-grade")

    def test_unversioned_dataset_is_not_compared(self):
        baseline = make_report("run-1", cer=0.10, dataset_version=None)
        latest = make_report("run-2", cer=0.30, dataset_version=None)
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "unpinned")
        self.assertIn("dataset_version", " ".join(report["differences"]))
        self.assertNotIn("accuracy-regression", codes(report))

    def test_missing_baseline_lane_does_not_claim_capability_change(self):
        baseline = make_report("run-1")
        baseline["aggregates"] = {}
        baseline["results"] = []
        latest = make_report("run-2", capabilities={"bbox": True})
        report = run_loop(latest, baseline)
        self.assertEqual(report["profiles"][0]["status"], "no-baseline")
        self.assertNotIn("capability-change", codes(report))

    def test_real_latest_over_mock_baseline_still_halts_on_cost(self):
        baseline = make_report("run-1", trigger="ci-mock")
        latest = make_report("run-2", cost=9.0)
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "non-decision-grade")
        self.assertIn("cost-ceiling", codes(report))
        self.assertTrue(report["halt_live_lane"])
        self.assertEqual(report["profiles"][0]["status"], "not-compared")
        self.assertIn("baseline is not decision-grade",
                      report["profiles"][0]["reason"])

    def test_mock_only_store_is_not_reported_as_empty(self):
        mock = make_report("mock", trigger="ci-mock")
        report = run_loop(None, None, reports=[mock])
        self.assertEqual(report["classification"], "non-decision-grade")
        self.assertIn("no-decision-grade-report", codes(report))

    def test_pins_extra_change_is_a_new_baseline(self):
        baseline = make_report("run-1")
        latest = make_report("run-2")
        latest["pins"]["extra"] = {"runtime": {"onnx": "1.20"}}
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "new-baseline")
        self.assertIn("extra", report["differences"])


class RegressionTests(unittest.TestCase):
    def test_accuracy_regression_is_high(self):
        baseline = make_report("run-1", cer=0.10)
        latest = make_report("run-2", cer=0.13)
        report = run_loop(latest, baseline)
        self.assertIn("accuracy-regression", codes(report))
        alert = next(a for a in report["alerts"]
                     if a["code"] == "accuracy-regression")
        self.assertEqual(alert["severity"], "high")

    def test_latency_regression_is_medium(self):
        baseline = make_report("run-1", p95=100.0)
        latest = make_report("run-2", p95=125.0)
        report = run_loop(latest, baseline)
        self.assertIn("latency-regression", codes(report))
        self.assertEqual(report["profiles"][0]["deltas"]["latency_p95_delta_pct"],
                         25.0)

    def test_cost_regression_is_medium(self):
        baseline = make_report("run-1", cost=1.0)
        latest = make_report("run-2", cost=1.3)
        report = run_loop(latest, baseline)
        self.assertIn("cost-regression", codes(report))

    def test_cost_above_ceiling_halts_the_live_lane(self):
        latest = make_report("run-1", cost=6.0)
        report = run_loop(latest)
        self.assertIn("cost-ceiling", codes(report))
        self.assertTrue(report["halt_live_lane"])
        alert = next(a for a in report["alerts"] if a["code"] == "cost-ceiling")
        self.assertEqual(alert["severity"], "high")

    def test_cost_near_ceiling_warns_without_halting(self):
        latest = make_report("run-1", cost=4.5)
        report = run_loop(latest)
        self.assertIn("cost-ceiling-warning", codes(report))
        self.assertFalse(report["halt_live_lane"])

    def test_capability_change_is_reported(self):
        baseline = make_report("run-1", capabilities={"bbox": True})
        latest = make_report("run-2", capabilities={"bbox": False})
        report = run_loop(latest, baseline)
        self.assertIn("capability-change", codes(report))

    def test_capability_removal_is_reported(self):
        baseline = make_report("run-1", capabilities={"bbox": True})
        latest = make_report("run-2", capabilities={})
        report = run_loop(latest, baseline)
        self.assertIn("capability-change", codes(report))

    def test_not_compared_record_carries_no_deltas(self):
        baseline = make_report("run-1", cer=0.10)
        latest = make_report("run-2", cer=0.30, case_set_sha256="d" * 64)
        report = run_loop(latest, baseline)
        record = report["profiles"][0]
        self.assertEqual(record["status"], "not-compared")
        self.assertEqual(record["dimensions"], [])
        self.assertEqual(record["deltas"], {})

    def test_missing_dimensions_are_never_compared(self):
        baseline = make_report("run-1", cer=None, p95=None)
        latest = make_report("run-2", cer=None, p95=None)
        report = run_loop(latest, baseline)
        self.assertEqual(report["classification"], "comparable")
        self.assertEqual(report["profiles"][0]["status"], "not-measured")
        self.assertIn("not-measured", codes(report))
        self.assertNotIn("accuracy-regression", codes(report))
        self.assertNotIn("latency-regression", codes(report))

    def test_an_unrun_profile_lane_is_visible_not_pass(self):
        policy = copy.deepcopy(shipped_policy())
        policy["status"] = "approved"
        policy["profiles"][0]["status"] = "approved"
        policy["profiles"][0]["selected"] = {"channel_id": "localAi",
                                             "tier": "ppocr-v6-small"}
        # The report lanes carry a lane the approved policy does not select,
        # so the selected profile's lane is absent and must surface as not-run.
        baseline = make_report("run-1", channel="system", tier="default")
        latest = make_report("run-2", channel="system", tier="default")
        report = run_loop(latest, baseline, policy=policy)
        first = report["profiles"][0]
        self.assertEqual(first["status"], "not-run")
        self.assertIn("not run", first["reason"])

    def test_system_profile_resolves_the_host_descriptor_lane(self):
        # A system selection has no tier of its own: the loop must resolve it
        # to the report's single host|system|* lane (the host descriptor id),
        # so a measured system lane is compared instead of reading not-run.
        policy = copy.deepcopy(shipped_policy())
        profile = next(p for p in policy["profiles"]
                       if p["profile"] == "cost-sensitive-batch")
        profile["status"] = "approved"
        profile["selected"] = {"channel_id": "system", "provider_id": "system",
                               "tier": None, "model_profile": None}
        latest = make_report("run-2", channel="system", tier="apple-vision",
                             cer=0.10, cost=1.0)
        baseline = make_report("run-1", channel="system", tier="apple-vision",
                               cer=0.10, cost=1.0)
        report = run_loop(latest, baseline, policy=policy)
        record = next(r for r in report["profiles"]
                      if r["profile"] == "cost-sensitive-batch")
        self.assertEqual(record["status"], "compared")
        self.assertNotIn("not run", record["reason"] or "")


class CadenceTests(unittest.TestCase):
    def test_empty_store_is_a_missed_cadence(self):
        report = run_loop(None)
        self.assertEqual(report["classification"], "no-report")
        self.assertIn("cadence-missed", codes(report))
        self.assertIn("no local-manual", report["alerts"][0]["detail"])

    def test_fresh_report_has_no_cadence_alert(self):
        report = run_loop(make_report("run-1"))
        self.assertNotIn("cadence-missed", codes(report))
        self.assertNotIn("cadence-reminder", codes(report))

    def test_reminder_window(self):
        latest = make_report("run-1")
        report = run_loop(latest, now=NOW + timedelta(days=24))
        self.assertIn("cadence-reminder", codes(report))
        self.assertNotIn("cadence-missed", codes(report))

    def test_stale_report_is_a_missed_cadence(self):
        latest = make_report("run-1")
        report = run_loop(latest, now=NOW + timedelta(days=31))
        self.assertIn("cadence-missed", codes(report))

    def test_ci_mock_reports_do_not_satisfy_the_cadence(self):
        latest = make_report("run-1", trigger="ci-mock")
        report = run_loop(latest)
        self.assertIn("cadence-missed", codes(report))


class ReportValidationTests(unittest.TestCase):
    def load(self, report, tmp):
        path = Path(tmp) / "report.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return sl.load_report(path)

    def test_missing_schema_version_is_rejected(self):
        report = make_report("run-1")
        del report["schema_version"]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(sl.LoopError, "schema_version"):
                self.load(report, tmp)

    def test_unknown_trigger_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(sl.LoopError, "trigger"):
                self.load(make_report("run-1", trigger="nightly"), tmp)

    def test_naive_timestamp_is_rejected(self):
        report = make_report("run-1")
        report["generated_at"] = "2026-11-07T00:00:00"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(sl.LoopError, "timezone"):
                self.load(report, tmp)

    def test_loop_output_refuses_a_secret(self):
        latest = make_report("run-1")
        latest["dataset"]["dataset_version"] = "sk-abcdefgh12345678"
        with self.assertRaises(sl.ReportError):
            run_loop(latest)


class StoreAndOutputTests(unittest.TestCase):
    def test_scan_returns_reports_and_skipped_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "benchmark"
            good = store / "run-1"
            bad = store / "bad"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "benchmark-report.json").write_text(
                json.dumps(make_report("run-1")), encoding="utf-8")
            (bad / "benchmark-report.json").write_text("{", encoding="utf-8")
            reports, skipped = sl.scan_reports(store)
            self.assertEqual([r["run_id"] for r in reports], ["run-1"])
            self.assertEqual(len(skipped), 1)
            self.assertIn("bad", skipped[0])

    def test_skipped_report_is_surfaced(self):
        report = run_loop(make_report("run-1"), skipped=["bad/report.json"])
        self.assertIn("report-skipped", codes(report))
        self.assertEqual(report["skipped_reports"], ["bad/report.json"])

    def test_auto_selection_never_uses_a_newer_or_mock_report(self):
        reports = [
            make_report("run-1", generated_at="2026-11-07T00:00:00+00:00"),
            make_report("run-2", generated_at="2026-11-07T01:00:00+00:00"),
            make_report("mock", trigger="ci-mock",
                        generated_at="2026-11-07T02:00:00+00:00"),
        ]
        args = Namespace(latest=None, baseline=None)
        latest, baseline = sl._latest_and_baseline(args, reports, "local-manual")
        self.assertEqual((latest["run_id"], baseline["run_id"]),
                         ("run-2", "run-1"))

    def test_explicit_baseline_must_be_older_than_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            older = Path(tmp) / "older.json"
            newer = Path(tmp) / "newer.json"
            older.write_text(json.dumps(make_report(
                "run-1", generated_at="2026-11-07T00:00:00+00:00")),
                encoding="utf-8")
            newer.write_text(json.dumps(make_report(
                "run-2", generated_at="2026-11-07T01:00:00+00:00")),
                encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                code = sl.main(["--latest", str(older), "--baseline", str(newer),
                                "--store-dir", str(Path(tmp) / "none"),
                                "--output-dir", str(Path(tmp) / "loop")])
            self.assertEqual(code, 1)
            self.assertIn("older", err.getvalue())

    def test_baseline_without_a_latest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "baseline.json"
            baseline.write_text(json.dumps(make_report("run-1")),
                                encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                code = sl.main(["--baseline", str(baseline),
                                "--store-dir", str(Path(tmp) / "none"),
                                "--output-dir", str(Path(tmp) / "loop")])
            self.assertEqual(code, 1)
            self.assertIn("requires", err.getvalue())

    def test_report_is_deterministic(self):
        baseline = make_report("run-1", cer=0.10)
        latest = make_report("run-2", cer=0.20)
        first = run_loop(latest, baseline)
        second = run_loop(copy.deepcopy(latest), copy.deepcopy(baseline))
        self.assertEqual(json.dumps(first, sort_keys=True),
                         json.dumps(second, sort_keys=True))

    def test_write_emits_json_and_markdown(self):
        report = run_loop(make_report("run-1"))
        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = sl.write_loop(report, Path(tmp) / "loop")
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            self.assertIn("Selection loop", md_path.read_text(encoding="utf-8"))

    def test_cli_writes_both_files_and_prints(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "benchmark"
            for run_id, moment in (("run-1", "2026-11-07T00:00:00+00:00"),
                                   ("run-2", "2026-11-07T01:00:00+00:00")):
                folder = store / run_id
                folder.mkdir(parents=True)
                (folder / "benchmark-report.json").write_text(
                    json.dumps(make_report(run_id, generated_at=moment)),
                    encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = sl.main(["--store-dir", str(store),
                                "--now", "2026-11-07T02:00:00+00:00",
                                "--output-dir", str(Path(tmp) / "loop")])
            self.assertEqual(code, 0)
            self.assertIn("comparable", out.getvalue())
            self.assertTrue((Path(tmp) / "loop" / "selection-loop.json").is_file())

    def test_cli_missing_policy_is_a_clean_error(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = sl.main(["--policy", "missing-policy.json"])
        self.assertEqual(code, 1)
        self.assertIn("selection policy not found", err.getvalue())

    def test_cli_unreadable_latest_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                code = sl.main(["--latest", str(broken),
                                "--store-dir", str(Path(tmp) / "none"),
                                "--output-dir", str(Path(tmp) / "loop")])
            self.assertEqual(code, 1)
            self.assertIn("unreadable", err.getvalue())


if __name__ == "__main__":
    unittest.main()
