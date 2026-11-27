#!/usr/bin/env python3
"""Continuous-optimization loop for the OCR channel selection (benchmark doc §7).

The loop turns two benchmark reports plus the versioned selection policy into one
honest answer: *is the recorded selection still supported, and does anything need
to be re-baselined?* It never invents a measurement:

  * a report whose pins are incomplete is **not comparable** — no regression is
    claimed from it;
  * a changed SDK/engine/model/vendor version, fixture set or dataset version is
    a **new baseline**, not a regression;
  * dimensions that are `n/a (<reason>)` on either side are skipped, never read
    as zero;
  * accuracy (CER), p95 latency and cost are compared only when both sides carry
    a numeric value, against the thresholds in the policy;
  * a capability change is reported even when the metrics are unavailable;
  * a cost above the ceiling **halts the live lane** until a human re-opens the
    decision record;
  * the newest `trigger=local-manual` report older than the policy's cadence is
    an alert, and an empty store is reported as a missed cadence.

The policy is `wrappers/dart/config/selection_policy.json`, the build-time copy
of the benchmark doc §6 decision record. It is validated on every run so the
config and the record cannot drift apart silently.

Usage:
  python3 test/runners/selection_loop.py \
      --store-dir "$TMPDIR/KylinOCR/benchmark" --now 2026-11-07T00:00:00+00:00
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from benchmark_report import (REQUIRED_ROWS, ReportError,  # noqa: E402
                              assert_no_secrets, na)

SCHEMA_VERSION = "1.0"
POLICY_PATH = SDK_ROOT / "wrappers" / "dart" / "config" / "selection_policy.json"
CHANNELS = ("system", "localAi", "cloud")
CHANNEL_TIERS = {
    channel: sorted({tier for row_channel, tier in REQUIRED_ROWS
                     if row_channel == channel})
    for channel in CHANNELS
}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TRIGGERS = ("local-manual", "ci-mock")
COST_KEY = "cost_usd_per_1k_images"

_POLICY_FIELDS = ("schema_version", "policy_version", "effective_date", "owner",
                  "status", "cadence", "thresholds",
                  "cost_ceiling_usd_per_1k_images", "profiles", "rollback")
_THRESHOLDS = ("accuracy_cer_regression_abs", "latency_p95_regression_pct",
               "cost_regression_pct")
_REPORT_FIELDS = ("schema_version", "run_id", "trigger", "generated_at",
                  "content_hash", "case_set_sha256", "pins", "dataset",
                  "aggregates", "results")


class LoopError(RuntimeError):
    """The loop cannot decide honestly from the supplied inputs."""


def _read_json(path: Path, label: str) -> dict:
    path = Path(path)
    if not path.is_file():
        raise LoopError(f"{label} not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LoopError(f"{label} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise LoopError(f"{label} must be a JSON object")
    return data


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    # NaN/inf are not measurements: never let them silently pass a threshold.
    return value if math.isfinite(value) else None


def _time(value, label: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise LoopError(f"{label} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LoopError(f"{label} is not ISO-8601: {value!r}") from exc
    if parsed.tzinfo is None:
        raise LoopError(f"{label} must carry a timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _percent_delta(latest: float, baseline: float) -> float | None:
    if baseline == 0:
        return None
    return round((latest - baseline) / baseline * 100.0, 3)


def load_policy(path: Path = POLICY_PATH) -> dict:
    """Validate the build-time copy of the §6 decision record."""
    policy = _read_json(path, "selection policy")
    missing = [field for field in _POLICY_FIELDS if field not in policy]
    if missing:
        raise LoopError(f"selection policy is missing: {', '.join(missing)}")
    if policy["schema_version"] != SCHEMA_VERSION:
        raise LoopError("selection policy schema_version must be "
                        f"{SCHEMA_VERSION!r}")
    if policy["status"] not in ("provisional", "approved"):
        raise LoopError("selection policy status must be provisional or approved")
    for key in ("policy_version", "owner"):
        if not isinstance(policy[key], str) or not policy[key].strip():
            raise LoopError(f"selection policy {key} must be a non-empty string")
    if not _DATE.match(str(policy["effective_date"])):
        raise LoopError("effective_date must be YYYY-MM-DD")
    try:
        datetime.strptime(str(policy["effective_date"]), "%Y-%m-%d")
    except ValueError as exc:
        raise LoopError("effective_date must be YYYY-MM-DD") from exc
    cadence = policy["cadence"]
    if not isinstance(cadence, dict):
        raise LoopError("cadence must be an object")
    for key in ("max_age_days", "reminder_days"):
        value = _num(cadence.get(key))
        if value is None or value <= 0:
            raise LoopError(f"cadence.{key} must be a positive number")
    if _num(cadence["reminder_days"]) >= _num(cadence["max_age_days"]):
        raise LoopError("cadence.reminder_days must be below max_age_days")
    if cadence.get("trigger") not in TRIGGERS:
        raise LoopError(f"cadence.trigger must be one of {TRIGGERS}")
    if cadence["trigger"] != "local-manual":
        # Only a human-triggered local run may drive decision-grade alerts.
        raise LoopError("cadence.trigger must be 'local-manual': "
                        "ci-mock never produces accuracy data")
    thresholds = policy["thresholds"]
    if not isinstance(thresholds, dict):
        raise LoopError("thresholds must be an object")
    for key in _THRESHOLDS:
        value = _num(thresholds.get(key))
        if value is None or value <= 0:
            raise LoopError(f"thresholds.{key} must be a positive number")
    ceiling = _num(policy["cost_ceiling_usd_per_1k_images"])
    if ceiling is None or ceiling <= 0:
        raise LoopError("cost_ceiling_usd_per_1k_images must be positive")
    rollback = policy["rollback"]
    if not isinstance(rollback, dict) or not rollback.get("default_config"):
        raise LoopError("rollback.default_config is required")
    if not isinstance(rollback.get("trigger"), str) or not rollback["trigger"].strip():
        raise LoopError("rollback.trigger must be a non-empty string")
    provisional = policy["status"] == "provisional"
    profiles = policy["profiles"]
    if not isinstance(profiles, list) or not profiles:
        raise LoopError("profiles must be a non-empty list")
    for profile in profiles:
        if not isinstance(profile, dict):
            raise LoopError("profiles entries must be objects")
        name = profile.get("profile")
        if not isinstance(name, str) or not name:
            raise LoopError("every profile needs a name")
        selected = profile.get("selected")
        if not isinstance(selected, dict):
            raise LoopError(f"profile {name} has no selected object")
        channel = selected.get("channel_id")
        if channel not in CHANNELS:
            raise LoopError(f"profile {name} selects an unknown channel {channel!r}")
        if channel != "system":
            tier = selected.get("tier")
            if tier not in CHANNEL_TIERS[channel]:
                raise LoopError(
                    f"profile {name} selects unknown {channel} tier {tier!r}; "
                    f"expected one of {CHANNEL_TIERS[channel]}")
        if profile.get("status") not in ("provisional", "approved"):
            raise LoopError(f"profile {name} status must be provisional or approved")
        if provisional and channel != "system":
            # An unapproved record must not enable an unmeasured tier/vendor,
            # even when the individual profile has been flipped to approved.
            raise LoopError(f"policy is provisional but profile {name} selects "
                            f"{channel}; only the shipped system default may be enabled")
    assert_no_secrets(policy)
    return policy


def load_report(path: Path) -> dict:
    report = _read_json(path, "benchmark report")
    missing = [field for field in _REPORT_FIELDS if field not in report]
    if missing:
        raise LoopError(f"benchmark report is missing: {', '.join(missing)}")
    if report["schema_version"] != SCHEMA_VERSION:
        raise LoopError("benchmark report schema_version must be "
                        f"{SCHEMA_VERSION!r}")
    if not isinstance(report["run_id"], str) or not report["run_id"]:
        raise LoopError("benchmark report run_id must be a non-empty string")
    if report["trigger"] not in TRIGGERS:
        raise LoopError(f"benchmark report trigger must be one of {TRIGGERS}")
    _time(report["generated_at"], "benchmark report generated_at")
    if not isinstance(report["pins"], dict):
        raise LoopError("benchmark report pins must be an object")
    if not isinstance(report["aggregates"], dict):
        raise LoopError("benchmark report aggregates must be an object")
    if not isinstance(report["results"], list):
        raise LoopError("benchmark report results must be a list")
    if not isinstance(report["dataset"], dict):
        raise LoopError("benchmark report dataset must be an object")
    return report


def scan_reports(store_dir: Path) -> tuple[list[dict], list[str]]:
    """All readable reports under the store (oldest first) plus skipped paths."""
    store_dir = Path(store_dir)
    if not store_dir.is_dir():
        return [], []
    found: list[tuple[datetime, str, Path]] = []
    skipped: list[str] = []
    for path in sorted(store_dir.rglob("benchmark-report.json")):
        try:
            report = load_report(path)
        except LoopError:
            skipped.append(str(path))
            continue
        found.append((_time(report["generated_at"], "generated_at"),
                      report["run_id"], path))
    return ([json.loads(path.read_text(encoding="utf-8"))
             for _, _, path in sorted(found)], sorted(skipped))


def _summary(report: dict | None) -> dict:
    if report is None:
        return {"status": na("no report")}
    return {"run_id": report["run_id"],
            "generated_at": report["generated_at"],
            "content_hash": report["content_hash"],
            "dataset_version": (report["dataset"].get("dataset_version")
                                if isinstance(report["dataset"], dict) else None)}


def _comparison_key(report: dict) -> dict:
    pins = report["pins"]
    dataset = report["dataset"]
    return {
        # git_sha is provenance, not comparability: an unchanged engine/model/
        # fixture set stays comparable across an unrelated commit.
        "sdk_version": pins.get("sdk_version"),
        "missing_pins": pins.get("missing") or [],
        "platform": pins.get("platform"),
        "device": pins.get("device"),
        "engine": pins.get("engine"),
        "models": pins.get("models"),
        "vendors": pins.get("vendors"),
        "extra": pins.get("extra"),
        "case_set_sha256": report.get("case_set_sha256"),
        "dataset_version": (dataset.get("dataset_version")
                            if isinstance(dataset, dict) else None),
    }


def _differences(latest: dict, baseline: dict) -> list[str]:
    left, right = _comparison_key(latest), _comparison_key(baseline)
    return [key for key in left if _canonical(left[key]) != _canonical(right[key])]


def _host_system_tier(report: dict) -> str | None:
    """The host system lane's descriptor implementation id in this report.

    System conformance keys carry the host's actual descriptor implementation
    (`host|system|apple-vision` on a Darwin host, …); exactly one exists per
    report. Returns None when the report has none (or an ambiguous mix), so
    the profile surfaces as not-run instead of silently matching a guess.
    """
    tiers = {key.split("|")[2] for key in report.get("aggregates", {})
             if key.startswith("host|system|")}
    return tiers.pop() if len(tiers) == 1 else None


def _selected_aggregate(report: dict, selected: dict) -> dict | None:
    channel = selected["channel_id"]
    tier = selected.get("tier")
    if channel == "system":
        tier = _host_system_tier(report)
        if tier is None:
            return None
    else:
        tier = tier or "default"
    return report["aggregates"].get(f"host|{channel}|{tier}")


def _capabilities(report: dict, selected: dict) -> dict:
    channel = selected["channel_id"]
    fingerprint: dict[str, str] = {}
    for row in report["results"]:
        if row.get("lane") != "host" or row.get("channel") != channel:
            continue
        if channel == "system":
            tier = _host_system_tier(report)
            if tier is None or row.get("tier_or_vendor") != tier:
                continue
        else:
            tier = selected.get("tier") or "default"
            if row.get("tier_or_vendor") != tier:
                continue
        # An empty flag map is itself a capability statement: dropping it
        # must not hide a capability that disappeared from the report.
        fingerprint[str(row.get("case"))] = _canonical(
            row.get("capabilities") or {})
    return fingerprint


def _alert(code: str, severity: str, detail: str, action: str,
           profile: str | None = None, channel: str | None = None) -> dict:
    alert = {"code": code, "severity": severity, "detail": detail,
             "action": action}
    if profile is not None:
        alert["profile"] = profile
    if channel is not None:
        alert["channel"] = channel
    return alert


def _profile_record(profile: dict, latest: dict, baseline: dict | None,
                    policy: dict, comparable: bool, *,
                    latest_grade: bool = True,
                    reason: str = "no comparable baseline "
                                  "(new baseline or unpinned)"
                    ) -> tuple[dict, list[dict]]:
    name = profile["profile"]
    selected = profile["selected"]
    channel = selected["channel_id"]
    latest_aggregate = _selected_aggregate(latest, selected)
    baseline_aggregate = (_selected_aggregate(baseline, selected)
                          if baseline is not None else None)
    record = {"profile": name, "channel_id": channel,
              "tier": selected.get("tier") or "default",
              "status": "not-run", "dimensions": [], "deltas": {},
              "reason": None}
    alerts: list[dict] = []

    if not latest_grade:
        # A CI mock latest never carries validated accuracy or real cost, so it
        # can neither establish a baseline nor raise a metric alert.
        record["status"] = "not-decision-grade"
        record["reason"] = (f"{latest['trigger']} reports are not decision-grade; "
                            "CI never produces accuracy data")
        return record, alerts
    if latest_aggregate is None:
        record["reason"] = "the selected channel was not run in this report"
        return record, alerts
    if baseline_aggregate is None:
        record["status"] = "no-baseline"
        record["reason"] = "no baseline report carries this channel"
    else:
        record = _compare_aggregates(record, latest_aggregate,
                                     baseline_aggregate)
        if not comparable:
            record["status"] = "not-compared"
            record["reason"] = reason
            # A delta from an incomparable pair is not evidence: drop it so no
            # reader can mistake it for a measured regression.
            record["dimensions"] = []
            record["deltas"] = {}
        elif record["status"] == "compared":
            alerts += _regression_alerts(record, policy, name, channel)
        elif record["status"] == "not-measured":
            alerts.append(_alert(
                "not-measured", "info",
                f"{name}: {record['reason']}",
                "record the missing dimensions before claiming a regression",
                name, channel))

    # Only a lane that ran on both sides can be diffed; an absent lane is
    # "not run", never "capabilities removed".
    if comparable and baseline_aggregate is not None:
        left = _capabilities(latest, selected)
        right = _capabilities(baseline, selected)
        if left != right:
            alerts.append(_alert(
                "capability-change", "high",
                f"{name}: the reported capability set changed",
                "re-check the profile's capability gate and re-open the record",
                name, channel))

    # The cost ceiling is absolute: it applies even without a baseline because
    # an over-ceiling run already breaks the budget contract.
    cost = _latest_cost(latest_aggregate)
    if cost is not None:
        ceiling = _num(policy["cost_ceiling_usd_per_1k_images"])
        if cost > ceiling:
            alerts.append(_alert(
                "cost-ceiling", "high",
                f"{name}: {COST_KEY} {cost:g} exceeds the ceiling {ceiling:g}",
                "halt the live lane, revert to the shipped default and escalate",
                name, channel))
        elif cost >= ceiling * 0.8:
            alerts.append(_alert(
                "cost-ceiling-warning", "medium",
                f"{name}: {COST_KEY} {cost:g} is within 20 % of the ceiling "
                f"{ceiling:g}",
                "review cost before raising the ceiling", name, channel))
    return record, alerts


def _latest_cost(aggregate: dict) -> float | None:
    quality = aggregate.get("quality")
    return _num(quality.get(COST_KEY)) if isinstance(quality, dict) else None


def _compare_aggregates(record: dict, latest: dict, baseline: dict) -> dict:
    latest_quality = latest.get("quality")
    baseline_quality = baseline.get("quality")
    latest_cer = (_num(latest_quality.get("cer"))
                  if isinstance(latest_quality, dict) else None)
    baseline_cer = (_num(baseline_quality.get("cer"))
                    if isinstance(baseline_quality, dict) else None)
    latest_p95 = _num((latest.get("latency") or {}).get("p95_ms"))
    baseline_p95 = _num((baseline.get("latency") or {}).get("p95_ms"))
    latest_cost = _latest_cost(latest)
    baseline_cost = _latest_cost(baseline)

    compared: list[str] = []
    deltas: dict[str, float] = {}
    if latest_cer is not None and baseline_cer is not None:
        compared.append("accuracy_cer")
        deltas["accuracy_cer_delta"] = round(latest_cer - baseline_cer, 6)
    if latest_p95 is not None and baseline_p95 is not None:
        compared.append("latency_p95_ms")
        delta = _percent_delta(latest_p95, baseline_p95)
        if delta is not None:
            deltas["latency_p95_delta_pct"] = delta
    if latest_cost is not None and baseline_cost is not None:
        compared.append(COST_KEY)
        delta = _percent_delta(latest_cost, baseline_cost)
        if delta is not None:
            deltas["cost_delta_pct"] = delta

    record["deltas"] = deltas
    if compared:
        record["status"] = "compared"
        record["dimensions"] = compared
    else:
        record["status"] = "not-measured"
        record["reason"] = ("no comparable numeric dimension: both reports carry "
                            "n/a for CER, p95 latency and cost")
    return record


def _regression_alerts(record: dict, policy: dict, profile: str,
                       channel: str) -> list[dict]:
    thresholds = policy["thresholds"]
    alerts: list[dict] = []
    deltas = record["deltas"]
    if "accuracy_cer_delta" in deltas:
        limit = _num(thresholds["accuracy_cer_regression_abs"])
        if deltas["accuracy_cer_delta"] > limit:
            alerts.append(_alert(
                "accuracy-regression", "high",
                f"{profile}: CER rose {deltas['accuracy_cer_delta']:g} "
                f"(limit {limit:g} absolute)",
                "re-open the selection decision record before shipping",
                profile, channel))
    if "latency_p95_delta_pct" in deltas:
        limit = _num(thresholds["latency_p95_regression_pct"])
        if deltas["latency_p95_delta_pct"] > limit:
            alerts.append(_alert(
                "latency-regression", "medium",
                f"{profile}: p95 latency rose "
                f"{deltas['latency_p95_delta_pct']:g} % (limit {limit:g} %)",
                "investigate the device/profile or re-pin the baseline",
                profile, channel))
    if "cost_delta_pct" in deltas:
        limit = _num(thresholds["cost_regression_pct"])
        if deltas["cost_delta_pct"] > limit:
            alerts.append(_alert(
                "cost-regression", "medium",
                f"{profile}: cost rose {deltas['cost_delta_pct']:g} % "
                f"(limit {limit:g} %)",
                "review pricing and the cost ceiling", profile, channel))
    return alerts


def _cadence(reports: list[dict], policy: dict,
             now: datetime) -> tuple[dict, list[dict]]:
    cadence = policy["cadence"]
    trigger = cadence["trigger"]
    eligible = [report for report in reports if report["trigger"] == trigger]
    block = {"trigger": trigger, "newest": None, "age_days": na("no report"),
             "max_age_days": _num(cadence["max_age_days"])}
    if not eligible:
        return block, [_alert(
            "cadence-missed", "high",
            f"no {trigger} benchmark report exists in the store",
            "run the deterministic local benchmark and record a new run_id")]
    newest = max(_time(report["generated_at"], "generated_at")
                 for report in eligible)
    age_days = (now - newest).total_seconds() / 86400.0
    block["newest"] = newest.isoformat()
    block["age_days"] = round(age_days, 3)
    max_age = _num(cadence["max_age_days"])
    reminder = _num(cadence["reminder_days"])
    alerts: list[dict] = []
    if age_days > max_age:
        alerts.append(_alert(
            "cadence-missed", "high",
            f"newest {trigger} report is {age_days:.1f} days old "
            f"(limit {max_age:g} days)",
            "run the benchmark and re-pin the baseline"))
    elif age_days > max_age - reminder:
        alerts.append(_alert(
            "cadence-reminder", "medium",
            f"newest {trigger} report is {age_days:.1f} days old; "
            f"the {max_age:g}-day window closes in {max_age - age_days:.1f} days",
            "schedule the next deterministic run"))
    return block, alerts


def build_loop(*, latest: dict | None, baseline: dict | None, policy: dict,
               reports: list[dict], now: datetime,
               skipped: list[str] | None = None) -> dict:
    """The decision record the loop emits for one latest report."""
    cadence_block, alerts = _cadence(reports, policy, now)
    skipped = list(skipped or [])
    if skipped:
        alerts.append(_alert(
            "report-skipped", "medium",
            f"{len(skipped)} benchmark report(s) were ignored as unreadable or "
            f"incompatible with schema {SCHEMA_VERSION}: {', '.join(skipped)}",
            "repair or remove the incompatible report; it may be the newest run"))
    decision_trigger = policy["cadence"]["trigger"]
    decision_grade = (latest is not None
                      and latest["trigger"] == decision_trigger
                      and (baseline is None
                           or baseline["trigger"] == decision_trigger))

    if latest is None:
        classification = "no-report"
        comparable = False
        differences: list[str] = []
        profiles: list[dict] = []
        if reports:
            # Reports exist but none is decision-grade: say so rather than
            # pretending the store is empty.
            classification = "non-decision-grade"
            alerts.append(_alert(
                "no-decision-grade-report", "high",
                f"no {decision_trigger} report exists; {len(reports)} report(s) "
                "carry another trigger",
                "run the deterministic local benchmark before comparing"))
    elif not decision_grade:
        # CI mocks are never decision-grade: they can be checked for wiring but
        # must not be compared or alert on metrics. A real latest still reports
        # its own absolute cost, so the ceiling keeps holding.
        classification = "non-decision-grade"
        comparable = False
        differences = []
        alerts.append(_alert(
            "non-decision-grade", "high",
            f"latest/baseline trigger is not {decision_trigger!r} "
            f"(latest={latest['trigger']!r}"
            + (f", baseline={baseline['trigger']!r}" if baseline else "")
            + ")",
            "run the deterministic local benchmark before comparing or alerting"))
        reason = ("no comparable baseline: the baseline is not decision-grade"
                  if baseline is not None
                  else "no comparable baseline (new baseline or unpinned)")
        profiles = []
        for profile in policy["profiles"]:
            record, profile_alerts = _profile_record(
                profile, latest, baseline, policy, False,
                latest_grade=latest["trigger"] == decision_trigger,
                reason=reason)
            profiles.append(record)
            alerts += profile_alerts
    elif baseline is None:
        classification = "first-report"
        comparable = False
        differences = []
        profiles = []
    else:
        differences = _differences(latest, baseline)
        missing = (latest["pins"].get("missing") or []) + \
                  (baseline["pins"].get("missing") or [])
        unversioned = [
            f"{side} dataset has no dataset_version"
            for side, report in (("latest", latest), ("baseline", baseline))
            if not (isinstance(report["dataset"], dict)
                    and report["dataset"].get("dataset_version"))
        ]
        if missing or unversioned:
            classification = "unpinned"
            comparable = False
            differences = ([f"missing pins: {', '.join(sorted(set(missing)))}"]
                           if missing else []) + unversioned
        elif differences:
            classification = "new-baseline"
            comparable = False
        else:
            classification = "comparable"
            comparable = True
        profiles = []
        for profile in policy["profiles"]:
            record, profile_alerts = _profile_record(
                profile, latest, baseline, policy, comparable)
            profiles.append(record)
            alerts += profile_alerts

    if latest is not None and baseline is None and decision_grade:
        # A first report establishes the baseline; per-profile state is still
        # reported so an unrun lane is visible rather than assumed.
        for profile in policy["profiles"]:
            record, profile_alerts = _profile_record(
                profile, latest, None, policy, False)
            profiles.append(record)
            alerts += profile_alerts

    halt = any(alert["code"] == "cost-ceiling" for alert in alerts)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        "policy_version": policy["policy_version"],
        "policy_status": policy["status"],
        "latest": _summary(latest),
        "baseline": _summary(baseline),
        "classification": classification,
        "comparable": comparable,
        "differences": differences,
        "cadence": cadence_block,
        "profiles": profiles,
        "alerts": sorted(alerts, key=lambda alert: (alert["severity"],
                                                    alert["code"],
                                                    alert.get("profile", ""))),
        "halt_live_lane": halt,
        "rollback": policy["rollback"],
        "skipped_reports": skipped,
        "legend": {
            na("not measured").split(" (")[0]:
                "not measured; the parenthesised reason says why",
            "new-baseline": "pins/fixtures changed; no regression is claimed",
            "non-decision-grade": "CI mock reports never validate accuracy",
            "halt_live_lane": "true when a measured cost exceeds the policy ceiling",
        },
    }
    assert_no_secrets(report)
    return report


def _describe(summary: dict) -> str:
    """One readable label for a latest/baseline summary (never doubled)."""
    if summary.get("run_id"):
        return f"{summary['run_id']} ({summary.get('generated_at', '')})"
    return summary.get("status") or na("no report")


def render_markdown(report: dict) -> str:
    lines = [f"# Selection loop — policy `{report['policy_version']}` "
             f"(`{report['policy_status']}`)", ""]
    latest = report["latest"]
    baseline = report["baseline"]
    lines += [
        f"- Generated: `{report['generated_at']}`",
        f"- Latest: {_describe(latest)}",
        f"- Baseline: {_describe(baseline)}",
        f"- Classification: `{report['classification']}` "
        f"(comparable: {report['comparable']})",
        f"- Halt live lane: {report['halt_live_lane']}",
    ]
    if report.get("skipped_reports"):
        lines.append(f"- Skipped reports: {len(report['skipped_reports'])}")
    if report["differences"]:
        lines.append(f"- Differences: {', '.join(report['differences'])}")
    cadence = report["cadence"]
    age = cadence["age_days"]
    age_text = (str(age) if isinstance(age, str)
                else f"{age} days (limit {cadence['max_age_days']} days)")
    lines += ["", "## Cadence", "",
              f"- Trigger: `{cadence['trigger']}`",
              f"- Newest report: {cadence['newest'] or na('no report')}",
              f"- Age: {age_text}"]

    lines += ["", "## Profiles", "",
              "| Profile | Channel | Status | Dimensions | Deltas |",
              "|---|---|---|---|---|"]
    for profile in report["profiles"]:
        deltas = ", ".join(f"{key}={value:g}"
                           for key, value in sorted(profile["deltas"].items()))
        lines.append(f"| {profile['profile']} | {profile['channel_id']}"
                     f"/{profile['tier']} | {profile['status']} | "
                     f"{', '.join(profile['dimensions']) or profile['reason']} | "
                     f"{deltas or na('no numeric delta')} |")

    lines += ["", "## Alerts", ""]
    if report["alerts"]:
        lines += ["| Severity | Code | Profile | Detail | Action |",
                  "|---|---|---|---|---|"]
        for alert in report["alerts"]:
            lines.append(
                f"| {alert['severity']} | {alert['code']} | "
                f"{alert.get('profile', '-')} | {alert['detail']} | "
                f"{alert['action']} |")
    else:
        lines.append("No alert: the recorded selection is still supported.")

    rollback = report["rollback"]
    lines += ["", "## Rollback", "",
              f"- Default config: `{rollback['default_config']}`",
              f"- Trigger: {rollback['trigger']}"]
    return "\n".join(lines) + "\n"


def write_loop(report: dict, output_dir: Path) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        markdown = render_markdown(report)
        json_path = output_dir / "selection-loop.json"
        md_path = output_dir / "selection-loop.md"
        json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8")
        md_path.write_text(markdown, encoding="utf-8")
    except OSError as exc:
        raise LoopError(f"cannot write the loop report: {exc}") from exc
    return json_path, md_path


def _report_from(path: str) -> dict:
    return load_report(Path(path))


def _order(report: dict) -> tuple[datetime, str]:
    return (_time(report["generated_at"], "generated_at"), report["run_id"])


def _latest_and_baseline(args, reports: list[dict],
                         decision_trigger: str) -> tuple[dict | None, dict | None]:
    """Pick a latest/baseline pair that is ordered and decision-grade."""
    pool = [report for report in reports
            if report["trigger"] == decision_trigger]
    latest = _report_from(args.latest) if args.latest else (
        pool[-1] if pool else None)
    baseline = _report_from(args.baseline) if args.baseline else None
    if latest is None:
        if args.baseline:
            raise LoopError("--baseline requires a decision-grade latest report")
        return None, None
    if baseline is not None:
        if baseline["run_id"] == latest["run_id"]:
            raise LoopError("--latest and --baseline are the same run")
        if _order(baseline) >= _order(latest):
            raise LoopError("--baseline must be older than --latest")
        return latest, baseline
    older = [report for report in pool if _order(report) < _order(latest)]
    return latest, (older[-1] if older else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default_store = Path(tempfile.gettempdir()) / "KylinOCR" / "benchmark"
    parser.add_argument("--store-dir", default=str(default_store),
                        help="directory holding benchmark run folders")
    parser.add_argument("--latest", help="explicit latest benchmark-report.json")
    parser.add_argument("--baseline", help="explicit baseline benchmark-report.json")
    parser.add_argument("--policy", default=str(POLICY_PATH))
    parser.add_argument("--now", help="ISO-8601 reference time (default: now UTC)")
    parser.add_argument("--output-dir",
                        help="default: <store>/selection_loop/<latest run_id>")
    parser.add_argument("--print", action="store_true", dest="print_report",
                        help="print the markdown to stdout")
    args = parser.parse_args(argv)

    try:
        policy = load_policy(Path(args.policy))
        reports, skipped = scan_reports(Path(args.store_dir))
        now = (_time(args.now, "--now") if args.now
               else datetime.now(timezone.utc).replace(microsecond=0))
        latest, baseline = _latest_and_baseline(
            args, reports, policy["cadence"]["trigger"])
        report = build_loop(latest=latest, baseline=baseline, policy=policy,
                            reports=reports, now=now, skipped=skipped)
        run_id = latest["run_id"] if latest is not None else "no-report"
        output_dir = Path(args.output_dir) if args.output_dir else (
            Path(args.store_dir) / "selection_loop" / run_id)
        write_loop(report, output_dir)
        if args.print_report:
            print(render_markdown(report), end="")
        print(f"selection loop: {report['classification']}, "
              f"{len(report['alerts'])} alert(s), halt={report['halt_live_lane']}")
        return 0
    except (LoopError, ReportError) as exc:
        print(f"selection loop failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
