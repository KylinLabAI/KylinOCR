#!/usr/bin/env python3
"""Regression tests for `test/runners/benchmark_report.py` (RW-10).

The report is the only artefact a selection decision may cite, so the tests pin
the honesty rules: the required matrix is always present with SKIP (never
PASS/0) for unrun rows, missing quality/latency is `n/a (<reason>)`, only the
producer's `raw` profile is consumed, the run_id changes with any pinned input
or fixture change, on-device/medical rows stay separate, and credentials are
refused.

    python3 test/scripts/test_benchmark_report.py
"""

import dataclasses
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SDK_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = SDK_ROOT / "test" / "runners" / "benchmark_report.py"

SPEC = importlib.util.spec_from_file_location("benchmark_report", MODULE_PATH)
br = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = br
SPEC.loader.exec_module(br)

FIXED_AT = "2026-11-07T02:00:00+00:00"
SHA_A = hashlib.sha256(b"alpha").hexdigest()
SHA_B = hashlib.sha256(b"bingli").hexdigest()


def pins(**overrides) -> dict:
    base = {
        "sdk_version": "0.1.0",
        "git_sha": "a" * 40,
        "platform": {"os": "windows", "arch": "x64"},
        "device": {"kind": "host", "id": ""},
        "engine": {"det": "4.0.0"},
        "models": {},
        "vendors": {},
        "extra": {},
        "missing": [],
    }
    base.update(overrides)
    return base


def cell(channel="system", tier="default", fixture="alpha", status="PASS",
         latency=100, blocks=3, reason="", dataset_version="ds-1",
         descriptor_id=None):
    return {
        "descriptor_id": descriptor_id,
        "channel": channel,
        "tier_or_vendor": tier,
        "fixture": fixture,
        "image_sha256": SHA_A,
        "status": status,
        "reason": reason,
        "blocks": blocks,
        "latency_ms": latency,
        "orientation": "CW0",
        "selected_channel": channel,
        "fallback_used": False,
        "gt_source": "ocr_label:approved",
        "dataset_version": dataset_version,
    }


def conformance(cells, fixtures=None, dataset=None, coverage=None):
    return {
        "run_id": "conf-run",
        "cases": "benchmark",
        "fixtures": fixtures or [
            {"name": "alpha", "sha256": SHA_A},
            {"name": "bingli_mz_4.1_CCW90", "sha256": SHA_B},
        ],
        "performance_only": ["bingli_mz_4.1_CCW90"],
        "cells": cells,
        "dataset": dataset,
        "dataset_coverage": coverage,
    }


def device(cases, transport="android", status="PASS"):
    return {
        "run_id": "dev-run",
        "cases": "ALL",
        "fixtures": [
            {"name": "alpha", "sha256": SHA_A},
            {"name": "bingli_mz_4.1_CCW90", "sha256": SHA_B},
        ],
        "results": [{
            "transport": transport,
            "status": status,
            "reason": "",
            "cases": cases,
            "residue": [],
            "fixture_skips": [],
        }],
    }


DATASET = {
    "dataset_version": "ds-1",
    "engine_version": "rapidocr-3.3.0",
    "approved_count": 1,
    "image_count": 1,
    "warnings": [],
}


def catalog(*descriptor_ids):
    ids = descriptor_ids or br.DEFAULT_CATALOG_IDS
    return [{"id": descriptor_id, "type": descriptor_id.split("/", 1)[0],
             "available": True, "skip_reason": ""}
            for descriptor_id in ids]


class BuildTests(unittest.TestCase):
    def build(self, conf=None, dev=None, scores=None, policy=None, run_id="run-1",
              dataset=DATASET, overrides=None, catalog_rows=None):
        return br.build_report(
            conformance=conf, device=dev,
            pins=pins(**(overrides or {})),
            catalog=list(br.DEFAULT_CATALOG if catalog_rows is None else catalog_rows),
            catalog_source="synthetic-catalog",
            dataset=dataset, scores=scores, policy=policy,
            run_id=run_id, generated_at=FIXED_AT, trigger="local-manual",
            operator="tester")

    def test_required_matrix_always_present(self):
        report = self.build(conf=conformance([cell()]))
        rows = {(row["channel"], row["tier_or_vendor"]):
                row for row in report["comparison"]["rows"]}
        for channel, tier in br.REQUIRED_ROWS:
            self.assertIn((channel, tier), rows)
        missing = rows[("localAi", "ppocr-v6-small")]
        self.assertEqual(missing["status"], "SKIP")
        self.assertEqual(missing["latency"]["p50_ms"],
                         "n/a (not run in this report)")
        self.assertEqual(missing["quality"], "n/a (not run in this report)")
        self.assertEqual(missing["cases"], 0)

    def test_catalog_growth_creates_a_required_row(self):
        grown = catalog(*br.DEFAULT_CATALOG_IDS, "cloud/new-vendor")
        report = self.build(conf=conformance([cell()]), catalog_rows=grown)
        rows = {(row["channel"], row["tier_or_vendor"]):
                row for row in report["comparison"]["rows"]}
        added = rows[("cloud", "new-vendor")]
        self.assertEqual(added["status"], "SKIP")
        self.assertEqual(added["reason"], "not run in this report")
        self.assertIn("cloud/new-vendor", report["catalog"]["descriptor_ids"])

    def test_measured_descriptor_missing_from_catalog_fails(self):
        qwen_cell = cell(channel="cloud", tier="qwen", descriptor_id="cloud/qwen")
        reduced = catalog(*[descriptor_id for descriptor_id in br.DEFAULT_CATALOG_IDS
                            if descriptor_id != "cloud/qwen"])
        with self.assertRaisesRegex(br.ReportError,
                                    "cloud/qwen.*not in facade catalog"):
            self.build(conf=conformance([qwen_cell]), catalog_rows=reduced)

    def test_default_facade_catalog_converts_dataclass_descriptors(self):
        @dataclasses.dataclass
        class StubDescriptor:
            id: str
            type: str

        facade_module = types.SimpleNamespace(
            catalog=lambda: [StubDescriptor("cloud/qwen", "cloud")])
        kylin_module = types.SimpleNamespace(facade=facade_module)
        with mock.patch.dict(sys.modules, {"kylin_ocr": kylin_module,
                                           "kylin_ocr.facade": facade_module}):
            rows = br._required_rows(br._facade_catalog())
        self.assertIn(("cloud", "qwen"), rows)

    def test_host_system_and_ohos_device_lanes_reach_selection_loop(self):
        host_cell = cell(channel="system", tier="windows-auto", fixture="alpha")
        host_cell["descriptor_id"] = "system/windows-auto"
        dev = device([], transport="ohos", status="SKIP")
        dev["results"][0]["descriptor_id"] = "system/ohos-core-vision"
        dev["results"][0]["reason"] = "SKIP-with-reason: no --ohos-hap driver configured"
        report = self.build(conf=conformance([host_cell]), dev=dev)
        lanes = {lane["lane"] for lane in report["lanes"]}
        self.assertEqual(lanes, {"host", "on-device"})
        host_ids = [row["descriptor_id"] for row in report["results"]
                    if row["lane"] == "host"]
        device_ids = [row["descriptor_id"] for row in report["results"]
                      if row["lane"] == "on-device"]
        self.assertIn("system/windows-auto", host_ids)
        self.assertIn("system/ohos-core-vision", device_ids)
        self.assertTrue(any("no --ohos-hap driver configured" in (row.get("reason") or "")
                            for row in report["results"]
                            if row["lane"] == "on-device"))

        import tempfile
        spec = importlib.util.spec_from_file_location(
            "selection_loop", SDK_ROOT / "test" / "runners" / "selection_loop.py")
        selection = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        sys.modules[spec.name] = selection
        spec.loader.exec_module(selection)
        with tempfile.TemporaryDirectory(prefix="kylin-benchmark-loop-") as folder:
            path = Path(folder) / "benchmark-report.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(selection.load_report(path)["run_id"], report["run_id"])

    def test_measured_ohos_device_row_fills_catalog_comparison_row(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 3,
                       "latency_ms": 500}], transport="ohos")
        dev["results"][0]["descriptor_id"] = "system/ohos-core-vision"
        report = self.build(dev=dev)
        row = next(row for row in report["comparison"]["rows"]
                   if (row["channel"], row["tier_or_vendor"]) ==
                   ("system", "ohos-core-vision"))
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["source"], "measured")
        self.assertEqual(row["lane"], "on-device")
        self.assertEqual(row["descriptor_id"], "system/ohos-core-vision")
        self.assertEqual(row["cases"], 1)
        self.assertEqual(row["latency"]["p50_ms"], 500)
        self.assertEqual(row["reason"], "")

    def test_skipped_ohos_device_row_keeps_reason_in_comparison(self):
        dev = device([], transport="ohos", status="SKIP")
        dev["results"][0]["descriptor_id"] = "system/ohos-core-vision"
        dev["results"][0]["reason"] = "SKIP-with-reason: no ohos device connected"
        report = self.build(dev=dev)
        row = next(row for row in report["comparison"]["rows"]
                   if (row["channel"], row["tier_or_vendor"]) ==
                   ("system", "ohos-core-vision"))
        self.assertEqual(row["status"], "SKIP")
        self.assertEqual(row["source"], "measured")
        self.assertIn("no ohos device connected", row["reason"])
        self.assertNotEqual(row["reason"], "not run in this report")

    def test_v4_row_is_explicit(self):
        report = self.build(conf=conformance([cell()]))
        row = {r["tier_or_vendor"]: r for r in report["comparison"]["rows"]}[
            "ppocr-v4"]
        self.assertEqual(row["status"], "SKIP")
        self.assertEqual(row["source"], "matrix")

    def test_skip_never_counts_as_pass(self):
        report = self.build(conf=conformance([
            cell(status="SKIP", reason="SKIP-with-reason: no model", latency=None,
                 blocks=0)]))
        agg = report["aggregates"]["host|system|default"]
        self.assertEqual((agg["pass"], agg["fail"], agg["skip"]), (0, 0, 1))
        self.assertEqual(report["lanes"][0]["status"], "SKIP")

    def test_latency_percentiles_use_pass_samples_only(self):
        cells = [cell(latency=10), cell(latency=20, fixture="alpha"),
                 cell(latency=30, fixture="alpha"), cell(latency=40, fixture="alpha"),
                 cell(status="FAIL", latency=None, fixture="alpha", reason="boom")]
        report = self.build(conf=conformance(cells))
        agg = report["aggregates"]["host|system|default"]
        self.assertEqual(agg["latency"]["p50_ms"], 20)
        self.assertEqual(agg["latency"]["p95_ms"], 40)
        self.assertEqual(agg["latency"]["throughput_images_per_s"], 40.0)
        self.assertEqual(agg["fail"], 1)

    def test_quality_uses_raw_only(self):
        score = {"summary": {"raw": {"cer": 0.2, "accuracy": 0.8},
                             "normalized": {"cer": 0.0}},
                 "dataset_version": "ds-1", "labels_scored": 1}
        report = self.build(conf=conformance([cell()]), scores={"system": score})
        agg = report["aggregates"]["host|system|default"]
        self.assertEqual(agg["quality"]["profile"], "raw")
        self.assertEqual(agg["quality"]["cer"], 0.2)
        self.assertNotIn('"normalized": {', json.dumps(report))

    def test_skip_zero_defaults_become_na(self):
        report = self.build(conf=conformance([
            cell(status="SKIP", reason="SKIP-with-reason: no model",
                 latency=0, blocks=0)]))
        row = report["results"][0]
        self.assertIsNone(row["latency_ms"])
        self.assertIsNone(row["blocks"])
        latency = report["aggregates"]["host|system|default"]["latency"]
        self.assertEqual(latency["p50_ms"], "n/a (no PASS latency samples)")
        self.assertEqual(latency["throughput_images_per_s"],
                         "n/a (no PASS latency samples)")

    def test_case_level_failure_keeps_measured_pass_rows(self):
        dev = device([
            {"case": "alpha", "status": "PASS", "blocks": 2,
             "latency_ms": 100, "text": "kept measurement",
             "dataset_version": "ds-1", "fixture_sha256": SHA_A},
            {"case": "beta", "status": "FAIL", "reason": "no text recognized"},
        ], transport="ios-device")
        dev["results"][0]["case_failures"] = True
        report = self.build(dev=dev)
        rows = [r for r in report["results"] if r["lane"] == "on-device"]
        statuses = {r["case"]: r["status"] for r in rows}
        self.assertEqual(statuses["alpha"], "PASS")
        self.assertEqual(statuses["beta"], "FAIL")
        self.assertEqual(rows[0]["latency_ms"], 100)
        lane = next(r for r in report["comparison"]["rows"]
                    if r["channel"] == "device:ios-device")
        self.assertEqual(lane["status"], "FAIL")
        self.assertEqual(lane["pass"], 1)
        self.assertEqual(lane["fail"], 1)
        self.assertEqual(lane["latency"]["p50_ms"], 100)

    def test_transport_failure_overrides_case_pass(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 2,
                       "latency_ms": 300}], status="FAIL")
        dev["results"][0]["reason"] = "device residue after teardown"
        report = self.build(conf=conformance([cell()]), dev=dev)
        row = [r for r in report["results"] if r["lane"] == "on-device"][0]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("device residue", row["reason"])
        self.assertEqual(report["lanes"][1]["status"], "FAIL")

    def test_transport_failure_without_cases_still_fails_lane(self):
        dev = device([])
        dev["results"][0]["status"] = "FAIL"
        dev["results"][0]["reason"] = "install failed"
        report = self.build(conf=conformance([cell()]), dev=dev)
        self.assertEqual(report["lanes"][1]["status"], "FAIL")

    def test_medical_markers_are_all_classified(self):
        dev = device([
            {"case": "jiancha_xueye_2_CCW90", "status": "PASS", "blocks": 3},
            {"case": "tijian_na_1_CW0", "status": "PASS", "blocks": 3},
            {"case": "yaopi_na_1_CW90", "status": "PASS", "blocks": 3},
        ])
        report = self.build(conf=conformance([cell()]), dev=dev)
        self.assertEqual(
            sorted(row["case"] for row in report["on_device_medical"]["rows"]),
            sorted(["jiancha_xueye_2_CCW90", "tijian_na_1_CW0",
                    "yaopi_na_1_CW90"]))

    def test_medical_rows_are_not_aggregated(self):
        dev = device([{"case": "bingli_mz_4.1_CCW90", "status": "PASS",
                       "blocks": 9, "latency_ms": 500}])
        report = self.build(dev=dev)
        self.assertNotIn("on-device|device:android|", report["aggregates"])
        self.assertNotIn("device:android",
                         [row["channel"] for row in report["comparison"]["rows"]])

    def test_device_provenance_is_preserved(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 2,
                       "latency_ms": 25, "text": "recognized text",
                       "dataset_version": "ds-1", "fixture_sha256": SHA_A}],
                     transport="ios-device")
        report = self.build(dev=dev)
        rows = [row for row in report["results"]
                if row["lane"] == "on-device"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["image_sha256"], SHA_A)
        self.assertEqual(rows[0]["dataset_version"], "ds-1")
        self.assertEqual(rows[0]["metrics"]["text"], "recognized text")

    def test_score_is_never_attached_to_a_skip_only_lane(self):
        dev = device([{"case": "<android>", "status": "SKIP",
                       "reason": "SKIP-with-reason: no --android-apk driver configured"}])
        score = {"summary": {"raw": {"cer": 0.1}}, "dataset_version": "ds-1"}
        with self.assertRaisesRegex(br.ReportError, "no PASS rows"):
            self.build(dev=dev, scores={"device:android": score})

    def test_non_finite_score_is_a_clean_error(self):
        score = {"summary": {"raw": {"cer": float("inf")}},
                 "dataset_version": "ds-1"}
        with self.assertRaisesRegex(br.ReportError, "non-finite numeric value"):
            self.build(conf=conformance([cell()]), scores={"system": score})

    def test_oversized_latency_is_na_instead_of_crashing(self):
        report = self.build(conf=conformance([cell(latency=10 ** 1000)]))
        latency = report["aggregates"]["host|system|default"]["latency"]
        self.assertEqual(latency["p50_ms"], "n/a (no PASS latency samples)")
        self.assertEqual(latency["throughput_images_per_s"],
                         "n/a (no PASS latency samples)")

    def test_per_result_contract_fields(self):
        report = self.build(conf=conformance([cell(status="FAIL", reason="boom")]))
        row = report["results"][0]
        for key in ("case_id", "channel_id", "capabilities", "metrics", "error",
                    "provider_id", "vendor_model_id"):
            self.assertIn(key, row)
        self.assertEqual(row["error"], "boom")
        self.assertEqual(report["trigger"], "local-manual")
        for key in ("timestamp", "sdk_version", "git_sha", "engine_versions",
                    "platform", "device", "case_set_id", "case_set_sha256",
                    "selection_policy_version"):
            self.assertIn(key, report)

    def test_malformed_score_summary_is_a_clean_error(self):
        with self.assertRaisesRegex(br.ReportError, "summary.raw"):
            self.build(conf=conformance([cell()]),
                       scores={"system": {"summary": "not-an-object"}})

    def test_score_dataset_version_is_carried(self):
        score = {"summary": {"raw": {"cer": 0.2}}, "dataset_version": "ds-1"}
        report = self.build(conf=conformance([cell()]), scores={"system": score})
        self.assertEqual(
            report["aggregates"]["host|system|default"]["quality"]["dataset_version"],
            "ds-1")

    def test_missing_quality_is_na(self):
        report = self.build(conf=conformance([cell()]))
        agg = report["aggregates"]["host|system|default"]
        self.assertEqual(agg["quality"], "n/a (no approved score)")

    def test_unused_score_key_fails(self):
        score = {"summary": {"raw": {"cer": 0.2}}, "dataset_version": "ds-1"}
        with self.assertRaisesRegex(br.ReportError, "match no lane"):
            self.build(conf=conformance([cell()]), scores={"system:wrong": score})

    def test_unknown_status_becomes_fail(self):
        report = self.build(conf=conformance([cell(status="WEIRD")]))
        self.assertEqual(report["results"][0]["status"], "FAIL")
        self.assertIn("unknown status", report["results"][0]["reason"])

    def test_run_id_changes_with_fixture_bytes(self):
        one = self.build(conf=conformance([cell()]), run_id=None)
        other_conf = conformance([cell()], fixtures=[
            {"name": "alpha", "sha256": hashlib.sha256(b"other").hexdigest()}])
        two = self.build(conf=other_conf, run_id=None)
        self.assertNotEqual(one["content_hash"], two["content_hash"])
        self.assertNotEqual(one["run_id"], two["run_id"])

    def test_run_id_changes_with_sdk_version(self):
        one = self.build(conf=conformance([cell()]), run_id=None)
        two = self.build(conf=conformance([cell()]), run_id=None,
                         overrides={"sdk_version": "0.2.0"})
        self.assertNotEqual(one["run_id"], two["run_id"])

    def test_report_is_deterministic(self):
        first = self.build(conf=conformance([cell()]))
        second = self.build(conf=conformance([cell()]))
        self.assertEqual(json.dumps(first, sort_keys=True),
                         json.dumps(second, sort_keys=True))

    def test_device_rows_are_a_separate_lane(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 2,
                       "latency_ms": 350}])
        report = self.build(conf=conformance([cell()]), dev=dev)
        rows = [row for row in report["results"] if row["lane"] == "on-device"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["channel"], "device:android")
        device_row = [r for r in report["comparison"]["rows"]
                      if r["lane"] == "on-device"][0]
        self.assertEqual(device_row["latency"]["p50_ms"], 350)

    def test_medical_section_is_separate_and_not_comparable(self):
        dev = device([
            {"case": "bingli_mz_4.1_CCW90", "status": "PASS", "blocks": 9,
             "latency_ms": 500},
            {"case": "alpha", "status": "PASS", "blocks": 1, "latency_ms": 100},
        ])
        report = self.build(conf=conformance([cell()]), dev=dev)
        self.assertEqual([row["case"] for row in report["on_device_medical"]["rows"]],
                         ["bingli_mz_4.1_CCW90"])
        self.assertFalse(report["on_device_medical"]["comparable_with_synthetic"])
        self.assertEqual([row["case"] for row in report["on_device_other"]], ["alpha"])

    def test_device_without_latency_is_na_not_zero(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 2}])
        report = self.build(dev=dev)
        row = [r for r in report["comparison"]["rows"]
               if r["lane"] == "on-device"][0]
        self.assertEqual(row["latency"]["p50_ms"], "n/a (no PASS latency samples)")

    def test_dataset_block_carries_coverage_and_warnings(self):
        conf = conformance([cell()], dataset=DATASET,
                           coverage={"covered": 1, "selected": 2})
        report = self.build(conf=conf)
        self.assertEqual(report["dataset"]["dataset_version"], "ds-1")
        self.assertEqual(report["dataset"]["coverage"],
                         {"covered": 1, "selected": 2})

    def test_policy_version_is_recorded(self):
        report = self.build(conf=conformance([cell()]), policy={
            "status": "loaded", "policy_version": "1", "effective_date": "2026-11-07",
            "owner": "owner-a", "profiles": []})
        self.assertEqual(report["policy"]["policy_version"], "1")

    def test_credential_key_is_refused(self):
        with self.assertRaisesRegex(br.ReportError, "credential-looking field"):
            self.build(conf=conformance([cell()]),
                       overrides={"extra": {"api_key": "value"}})

    def test_credential_value_is_refused(self):
        with self.assertRaisesRegex(br.ReportError, "credential-looking value"):
            self.build(conf=conformance([
                cell(reason="Bearer abcdefghijklmnop")]))

    def test_github_token_value_is_refused(self):
        with self.assertRaisesRegex(br.ReportError, "credential-looking value"):
            self.build(conf=conformance([cell()]),
                       overrides={"extra": {"github": "ghp_" + "a" * 20}})

    def test_residue_with_case_pass_is_a_transport_failure(self):
        dev = device([{"case": "alpha", "status": "PASS", "blocks": 2,
                       "latency_ms": 300}])
        dev["results"][0]["residue"] = ["/sdcard/leftover.png"]
        report = self.build(dev=dev)
        row = [r for r in report["results"] if r["lane"] == "on-device"][0]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("residue after teardown", row["reason"])
        self.assertEqual(report["lanes"][1]["status"], "FAIL")

    def test_undecodable_json_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "score.json"
            broken.write_bytes(b"\xff\xfe\x00not-json")
            with self.assertRaisesRegex(br.ReportError, "unreadable"):
                br._read_json(broken, "score")

    def test_non_dict_dataset_block_is_a_clean_error(self):
        with self.assertRaisesRegex(br.ReportError, "dataset block"):
            self.build(conf=conformance([cell()]), dataset="oops")

    def test_non_dict_coverage_is_a_clean_error(self):
        with self.assertRaisesRegex(br.ReportError, "dataset_coverage"):
            self.build(conf=conformance([cell()], coverage="oops"))

    def test_auto_run_id_is_content_only_and_deterministic(self):
        def run():
            return br.build_report(
                conformance=conformance([cell()]), pins=pins(),
                catalog=list(br.DEFAULT_CATALOG), catalog_source="synthetic-catalog",
                dataset=DATASET, generated_at=None, operator="tester")
        first, second = run(), run()
        self.assertEqual(first["run_id"], first["content_hash"][:16])
        self.assertEqual(first["run_id"], second["run_id"])

    def test_explicit_run_id_is_bound_to_the_content(self):
        report = self.build(conf=conformance([cell()]))
        self.assertEqual(report["run_id"],
                         f"run-1-{report['content_hash'][:8]}")

    def test_no_rows_is_refused(self):
        with self.assertRaisesRegex(br.ReportError, "no measured rows"):
            self.build(conf=conformance([]))

    def test_missing_pins_are_reported(self):
        report = self.build(conf=conformance([cell()]),
                            overrides={"sdk_version": None, "git_sha": None})
        self.assertEqual(report["pins"]["missing"], ["git_sha", "sdk_version"])


class MarkdownTests(unittest.TestCase):
    def setUp(self):
        self.report = br.build_report(
            conformance=conformance([cell()]), pins=pins(),
            catalog=list(br.DEFAULT_CATALOG), catalog_source="synthetic-catalog",
            dataset=DATASET, run_id="run-1", generated_at=FIXED_AT,
            operator="tester")

    def test_legend_and_na_are_explicit(self):
        text = br.render_markdown(self.report)
        self.assertIn("`n/a`", text)
        self.assertIn("n/a (no approved score)", text)
        self.assertIn("n/a (not run in this report)", text)
        self.assertIn("SKIP", text)

    def test_comparison_table_reports_throughput(self):
        text = br.render_markdown(self.report)
        self.assertIn("throughput (img/s)", text)
        self.assertIn("10.0", text)

    def test_medical_section_header(self):
        text = br.render_markdown(self.report)
        self.assertIn("On-device medical fixtures (not comparable)", text)
        self.assertIn("not comparable with synthetic cases", text)

    def test_comparison_table_lists_all_tiers(self):
        text = br.render_markdown(self.report)
        for tier in ("apple-vision", "ppocr-v4", "ppocr-v6-small", "deepseek",
                     "glm", "qwen"):
            self.assertIn(tier, text)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylin-report-test-"))
        self.conf_path = self.tmp / "conformance.json"
        self.conf_path.write_text(json.dumps(conformance([cell()])),
                                  encoding="utf-8")
        self.catalog_path = self.tmp / "catalog.json"
        self.catalog_path.write_text(json.dumps(catalog()), encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = br.main([
                "--conformance", str(self.conf_path),
                "--catalog", str(self.catalog_path),
                "--generated-at", FIXED_AT,
                "--run-id", "run-cli",
                "--pin", "sdk.version=0.1.0",
                "--pin", "git.sha=" + "a" * 40,
                "--output-dir", str(self.tmp / "bench"),
            ] + extra)
        return code, out.getvalue()

    def test_cli_writes_json_and_markdown(self):
        code, out = self.run_main([])
        self.assertEqual(code, 0)
        output = Path(out.strip())
        self.assertTrue((output / "benchmark-report.json").is_file())
        self.assertTrue((output / "benchmark-report.md").is_file())
        report = json.loads((output / "benchmark-report.json").read_text(
            encoding="utf-8"))
        self.assertTrue(report["run_id"].startswith("run-cli-"))
        self.assertTrue(report["run_id"].endswith(report["content_hash"][:8]))

    def test_cli_missing_explicit_policy_is_an_error(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = br.main([
                "--conformance", str(self.conf_path),
                "--catalog", str(self.catalog_path),
                "--policy", str(self.tmp / "missing-policy.json"),
                "--pin", "sdk.version=0.1.0",
                "--pin", "git.sha=" + "a" * 40,
                "--output-dir", str(self.tmp / "bench"),
            ])
        self.assertEqual(code, 1)
        self.assertIn("selection policy not found", err.getvalue())

    def test_cli_accepts_repo_output(self):
        from unittest import mock
        output_dir = self.tmp / "in-repo" / "reports"
        with mock.patch.object(br, "SDK_ROOT", self.tmp):
            with redirect_stdout(io.StringIO()):
                code = br.main([
                    "--conformance", str(self.conf_path),
                    "--catalog", str(self.catalog_path),
                    "--generated-at", FIXED_AT, "--run-id", "run-cli",
                    "--output-dir", str(output_dir),
                ])
        self.assertEqual(code, 0)
        reports = list(output_dir.rglob("benchmark-report.json"))
        self.assertEqual(len(reports), 1)

    def test_cli_dataset_version_mismatch_fails(self):
        score = self.tmp / "score.json"
        score.write_text(json.dumps({
            "summary": {"raw": {"cer": 0.1}}, "dataset_version": "ds-2"}),
                         encoding="utf-8")
        conf = conformance([cell()], dataset=DATASET)
        self.conf_path.write_text(json.dumps(conf), encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            code, _ = self.run_main(["--score", f"system={score}"])
        self.assertEqual(code, 1)
        self.assertIn("different dataset version", err.getvalue())

    def test_cli_nothing_to_report(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = br.main(["--output-dir", str(self.tmp)])
        self.assertEqual(code, 1)
        self.assertIn("nothing to report", err.getvalue())


if __name__ == "__main__":
    unittest.main()
