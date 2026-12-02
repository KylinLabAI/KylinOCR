#!/usr/bin/env python3
"""Deterministic ALL-lane benchmark report (AC-17, benchmark doc §5.3/§7/§9).

The report is the only place where a selection decision may come from. It pins
what was actually measured and refuses to invent the rest:

  * every run pins SDK / git / engine / model / vendor / platform / device and
    the hash of the fixture set; the `run_id` changes when any pinned input or
    fixture changes;
  * conformance cells (host lanes) and device-harness cases (on-device lanes)
    are reported side by side, but never merged into one score;
  * the comparison table is derived from the facade catalog descriptor ids;
    every catalog row that was not run is `SKIP` with an explicit reason, never
    PASS and never a zero, and a measured descriptor absent from the catalog
    fails the report;
  * any missing quality/latency dimension is the string `n/a (<reason>)`;
  * quality is the producer's `summary.raw` only (never `normalized`);
  * the medical on-device fixtures are reported in a separate section and are
    marked not comparable with the synthetic set;
  * the report is written to `$TMPDIR/KylinOCR/benchmark/<run_id>/` only, and
    credential-looking keys/values are rejected.

Usage:
  python3 test/runners/benchmark_report.py \
      --conformance "$TMPDIR/KylinOCR/conformance.json" \
      --device "$TMPDIR/KylinOCR/device/device_harness.json" \
      --score system="$TMPDIR/KylinOCR/score-system.json" \
      --pin sdk.version=0.1.0 --pin engine.det=4.0.0
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import platform
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]

SCHEMA_VERSION = "1.0"
CATALOG_TYPES = ("system", "localAi", "cloud")
MEDICAL_MARKERS = ("bingli", "jiancha", "tijian", "yaopi", "medical")


def _required_rows(catalog: list) -> tuple[tuple[str, str], ...]:
    """Derive host comparison rows from facade catalog descriptor ids."""
    if not isinstance(catalog, list) or not catalog:
        raise ReportError("facade catalog must be a non-empty descriptor list")
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for descriptor in catalog:
        if not isinstance(descriptor, dict):
            raise ReportError("facade catalog descriptors must be objects")
        descriptor_id = descriptor.get("id")
        if not isinstance(descriptor_id, str) or descriptor_id.count("/") != 1:
            raise ReportError(
                f"facade catalog descriptor has invalid id: {descriptor_id!r}")
        channel, tier = descriptor_id.split("/", 1)
        if channel not in CATALOG_TYPES or not tier:
            raise ReportError(
                f"facade catalog descriptor id is not supported: {descriptor_id!r}")
        declared_type = descriptor.get("type")
        if declared_type is not None and declared_type != channel:
            raise ReportError(
                f"facade catalog descriptor {descriptor_id!r} declares type "
                f"{declared_type!r}")
        if descriptor_id in seen:
            raise ReportError(f"facade catalog descriptor id is duplicated: {descriptor_id}")
        seen.add(descriptor_id)
        rows.append((channel, tier))
    return tuple(rows)


def _descriptor_ids(required_rows: tuple[tuple[str, str], ...]) -> list[str]:
    return [f"{channel}/{tier}" for channel, tier in required_rows]


# Compatibility fallback for consumers that need a catalog shape at import
# time (selection_loop policy validation). build_report never uses this: it
# requires an explicit catalog from the facade or --catalog.
DEFAULT_CATALOG_IDS = (
    "system/apple-vision",
    "system/android-auto",
    "system/windows-auto",
    "system/ohos-core-vision",
    "localAi/ppocr-v4",
    "localAi/ppocr-v6-tiny",
    "localAi/ppocr-v6-small",
    "localAi/ppocr-v6-medium",
    "cloud/deepseek",
    "cloud/glm",
    "cloud/qwen",
)
DEFAULT_CATALOG = [{"id": descriptor_id, "type": descriptor_id.split("/", 1)[0]}
                   for descriptor_id in DEFAULT_CATALOG_IDS]
REQUIRED_ROWS = _required_rows(DEFAULT_CATALOG)

STATUSES = ("PASS", "FAIL", "SKIP")

_SECRET_KEY = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential)",
    re.IGNORECASE)
_SECRET_VALUE = re.compile(
    r"(sk-[A-Za-z0-9]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|Bearer\s+[A-Za-z0-9._-]{12,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|A(?:KIA|SIA)[A-Z0-9]{12,})")


class ReportError(RuntimeError):
    """The report cannot be produced honestly from the supplied inputs."""


def na(reason: str) -> str:
    """The only spelling of 'not measured': never 0, never guessed."""
    return f"n/a ({reason})"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def _reject_json_constant(name: str):
    raise ValueError(f"non-finite JSON constant {name} is not a measurement")


def _parse_json_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {text} is not a measurement")
    return value


def _assert_finite_numbers(value, label: str) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if not _finite_number(value):
            raise ReportError(f"{label} contains a non-finite numeric value")
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_finite_numbers(item, f"{label}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_numbers(item, f"{label}[{index}]")


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _read_json(path: Path, label: str) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ReportError(f"{label} not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"),
                          parse_constant=_reject_json_constant,
                          parse_float=_parse_json_float)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ReportError(f"{label} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise ReportError(f"{label} must be a JSON object")
    return data


def _read_catalog_json(path: Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        raise ReportError(f"facade catalog not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"),
                          parse_constant=_reject_json_constant,
                          parse_float=_parse_json_float)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ReportError(f"facade catalog is unreadable: {exc}") from exc
    if not isinstance(data, list):
        raise ReportError("facade catalog must be a JSON list")
    return data


def assert_no_secrets(value, path: str = "$") -> None:
    """Credential values never enter a report (benchmark doc §5.3)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if item not in (None, "", na("not pinned")) and _SECRET_KEY.search(str(key)):
                raise ReportError(
                    f"refusing to write a credential-looking field: {path}.{key}")
            assert_no_secrets(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            assert_no_secrets(item, f"{path}[{index}]")
    elif isinstance(value, str) and _SECRET_VALUE.search(value):
        raise ReportError(f"refusing to write a credential-looking value at {path}")


def _percentile(values: list[float], pct: int) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100.0 * len(ordered)) - 1)
    return round(ordered[index], 3)


def _latency_metrics(rows: list[dict]) -> dict:
    samples = [row["latency_ms"] for row in rows
               if row["status"] == "PASS"
               and _finite_number(row.get("latency_ms"))
               and row["latency_ms"] >= 0]
    if not samples:
        reason = "no PASS latency samples"
        return {"p50_ms": na(reason), "p95_ms": na(reason),
                "throughput_images_per_s": na(reason)}
    positive = [sample for sample in samples if sample > 0]
    throughput = (round(len(positive) * 1000.0 / sum(positive), 3)
                  if positive else na("no positive PASS latency samples"))
    return {"p50_ms": _percentile(samples, 50),
            "p95_ms": _percentile(samples, 95),
            "throughput_images_per_s": throughput}


def _fixtures_of(*reports: dict | None) -> list[dict]:
    fixtures: dict[str, str] = {}
    for report in reports:
        if not report:
            continue
        entries = report.get("fixtures")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                raise ReportError("fixtures entries must be objects")
            name = entry.get("name")
            digest = entry.get("sha256")
            if not isinstance(name, str) or not name:
                raise ReportError("fixture names must be non-empty strings")
            if not isinstance(digest, str) or not re.match(r"^[0-9a-f]{64}$", digest):
                raise ReportError(f"fixture {name!r} has no lowercase sha256")
            if name in fixtures and fixtures[name] != digest:
                raise ReportError(f"fixture {name!r} has conflicting digests")
            fixtures[name] = digest
    return [{"name": name, "sha256": fixtures[name]}
            for name in sorted(fixtures)]


def _score_entries(paths: list[str]) -> tuple[dict, str | None]:
    scores: dict[str, dict] = {}
    dataset_version: str | None = None
    for spec in paths:
        if "=" not in spec:
            raise ReportError(f"--score must be KEY=PATH, got {spec!r}")
        key, raw_path = spec.split("=", 1)
        if not key or not raw_path:
            raise ReportError(f"--score must be KEY=PATH, got {spec!r}")
        data = _read_json(Path(raw_path), f"score for {key}")
        summary = data.get("summary")
        raw = summary.get("raw") if isinstance(summary, dict) else None
        if not isinstance(raw, dict):
            if isinstance(data.get("raw"), dict):
                raw = data["raw"]
            else:
                raise ReportError(
                    f"score for {key} has no summary.raw (normalized is not consumed)")
        version = data.get("dataset_version")
        if version is not None and dataset_version not in (None, version):
            raise ReportError("scores mix dataset versions")
        dataset_version = version
        scores[key] = {"summary": {"raw": raw},
                       "labels_scored": data.get("labels_scored"),
                       "dataset_version": version,
                       "source": Path(raw_path).name}
    return scores, dataset_version


def _conformance_rows(report: dict | None) -> list[dict]:
    if not report:
        return []
    cells = report.get("cells")
    if not isinstance(cells, list):
        raise ReportError("conformance report has no cells list")
    rows: list[dict] = []
    for cell in cells:
        if not isinstance(cell, dict):
            raise ReportError("conformance cells must be objects")
        channel = cell.get("channel")
        tier = cell.get("tier_or_vendor")
        descriptor_id = cell.get("descriptor_id")
        if not isinstance(channel, str) or not channel:
            raise ReportError("conformance cell is missing channel")
        status = str(cell.get("status", "")) or "FAIL"
        latency = cell.get("latency_ms")
        blocks = cell.get("blocks")
        # A SKIP/FAIL cell often carries the harness zero defaults; a zero
        # would read as a real measurement, so drop it to `n/a`.
        if not _finite_number(latency) or (status != "PASS" and latency <= 0):
            latency = None
        if isinstance(blocks, bool) or not isinstance(blocks, int) or blocks <= 0:
            blocks = None
        rows.append({
            "lane": "host",
            "case_id": f"{channel}/{tier or '-'}/{cell.get('fixture')}",
            "channel": channel,
            "channel_id": channel,
            "tier_or_vendor": str(tier) if tier is not None else "",
            "descriptor_id": (str(descriptor_id) if isinstance(descriptor_id, str)
                              and descriptor_id else None),
            "case": cell.get("fixture"),
            "image_sha256": cell.get("image_sha256"),
            "status": status,
            "reason": cell.get("reason") or "",
            "blocks": blocks,
            "latency_ms": latency,
            "orientation": cell.get("orientation"),
            "selected_channel": cell.get("selected_channel"),
            "fallback_used": cell.get("fallback_used"),
            "gt_source": cell.get("gt_source"),
            "dataset_version": cell.get("dataset_version"),
            "provider_id": (str(tier) if channel == "cloud" and tier else None),
            "vendor_model_id": (str(tier) if channel == "localAi" and tier else None),
            "capabilities": cell.get("capabilities") or {},
            "metrics": {"blocks": blocks, "latency_ms": latency,
                        "orientation": cell.get("orientation")},
            "error": (cell.get("reason") or "") if status == "FAIL" else None,
        })
    return rows


def _device_rows(report: dict | None) -> list[dict]:
    if not report:
        return []
    results = report.get("results")
    if not isinstance(results, list):
        raise ReportError("device report has no results list")
    rows: list[dict] = []
    for result in results:
        if not isinstance(result, dict):
            raise ReportError("device results must be objects")
        transport = result.get("transport")
        if not isinstance(transport, str) or not transport:
            raise ReportError("device result is missing transport")
        transport_status = str(result.get("status") or "").upper()
        transport_reason = result.get("reason") or ""
        residue = result.get("residue")
        if residue:
            # A device that was not cleaned up is never PASS, whatever the
            # per-case payload says: residue means the run cannot be trusted.
            detail = (", ".join(str(item) for item in residue)
                      if isinstance(residue, (list, tuple)) else str(residue))
            transport_status = "FAIL"
            transport_reason = (f"{transport_reason}; residue after teardown: {detail}"
                                if transport_reason else
                                f"residue after teardown: {detail}")
        cases = result.get("cases") or []
        if not isinstance(cases, list):
            raise ReportError(f"{transport}: cases must be a list")
        if transport_status in ("FAIL", "SKIP") and not cases:
            # A transport that never started has no cases; keep one explicit
            # row so its reason and descriptor id survive into the report.
            cases = [{"case": f"<{transport}>", "status": transport_status,
                      "reason": transport_reason or "transport unavailable"}]
        for case in cases:
            if not isinstance(case, dict):
                raise ReportError("device cases must be objects")
            status = str(case.get("status", "")) or "FAIL"
            reason = case.get("reason") or transport_reason
            run_level_failure = (transport_status == "FAIL"
                                 and not result.get("case_failures"))
            if run_level_failure or result.get("residue"):
                # A teardown/residue or run-level failure fails the transport
                # even when a case reported PASS: never let a failed lane look
                # green. A case-level failure keeps the per-case rows (and
                # their measured samples) visible; the lane still reports
                # FAIL via its fail count.
                status = "FAIL"
                reason = (f"transport {transport} failed: "
                          f"{transport_reason or 'no reason recorded'}")
            elif transport_status == "SKIP":
                status = "SKIP"
                reason = transport_reason or "transport unavailable"
            latency = case.get("latency_ms")
            blocks = case.get("blocks")
            if not _finite_number(latency) or (status != "PASS" and latency <= 0):
                latency = None
            if isinstance(blocks, bool) or not isinstance(blocks, int) or blocks <= 0:
                blocks = None
            rows.append({
                "lane": "on-device",
                "case_id": f"device:{transport}/-/{case.get('case')}",
                "channel": f"device:{transport}",
                "channel_id": f"device:{transport}",
                "descriptor_id": (str(result.get("descriptor_id"))
                                  if isinstance(result.get("descriptor_id"), str)
                                  and result.get("descriptor_id") else None),
                "tier_or_vendor": "",
                "case": case.get("case"),
                "image_sha256": case.get("fixture_sha256"),
                "status": status,
                "reason": reason,
                "blocks": blocks,
                "latency_ms": latency,
                "orientation": case.get("orientation"),
                "selected_channel": None,
                "fallback_used": None,
                "gt_source": "none/performance-only",
                "dataset_version": (case.get("dataset_version")
                                    or result.get("dataset_version")),
                "provider_id": None,
                "vendor_model_id": None,
                "capabilities": case.get("capabilities") or {},
                "metrics": {"blocks": blocks, "latency_ms": latency,
                            "orientation": case.get("orientation"),
                            "text": case.get("text")},
                "error": (reason or "") if status == "FAIL" else None,
            })
    return rows


def _aggregates(rows: list[dict], scores: dict) -> dict:
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        groups.setdefault((row["lane"], row["channel"], row["tier_or_vendor"]),
                          []).append(row)
    aggregates: dict[str, dict] = {}
    used_scores: set[str] = set()
    for (lane, channel, tier), group in sorted(groups.items()):
        counts = {status: sum(1 for row in group if row["status"] == status)
                  for status in STATUSES}
        key = f"{lane}|{channel}|{tier}"
        descriptors = {row.get("descriptor_id") for row in group
                       if row.get("descriptor_id")}
        descriptor_id = descriptors.pop() if len(descriptors) == 1 else None
        reason = next((row.get("reason") for row in group if row.get("reason")), "")
        score = None
        score_key = (f"{channel}:{tier}" if f"{channel}:{tier}" in scores
                     else channel if channel in scores else None)
        if score_key is not None:
            if counts["PASS"] == 0:
                raise ReportError(
                    f"score {score_key} has no PASS rows in {key}; "
                    "refusing to attach a score to a SKIP/FAIL lane")
            score = scores[score_key]
            used_scores.add(score_key)
        if score is not None:
            summary = score.get("summary")
            raw = summary.get("raw") if isinstance(summary, dict) else None
            if not isinstance(raw, dict):
                raise ReportError(
                    f"score for {channel}:{tier} has no summary.raw "
                    "(normalized is not consumed)")
            _assert_finite_numbers(raw, f"score {score_key}.summary.raw")
            quality = {"profile": "raw",
                       "dataset_version": score.get("dataset_version"),
                       **raw}
        else:
            quality = na("no approved score")
        aggregates[key] = {
            "lane": lane,
            "channel": channel,
            "tier_or_vendor": tier,
            "descriptor_id": descriptor_id,
            "reason": reason,
            "cases": len(group),
            "pass": counts["PASS"],
            "fail": counts["FAIL"],
            "skip": counts["SKIP"],
            "latency": _latency_metrics(group),
            "quality": quality,
            "score_source": score.get("source") if score is not None else None,
        }
    unused = sorted(set(scores) - used_scores)
    if unused:
        raise ReportError(f"--score keys match no lane: {', '.join(unused)}")
    return aggregates


def _comparison(aggregates: dict,
                required_rows: tuple[tuple[str, str], ...]) -> dict:
    rows: list[dict] = []
    seen: set[tuple] = set()
    for channel, tier in required_rows:
        descriptor = f"{channel}/{tier}"
        key = f"host|{channel}|{tier}"
        if key not in aggregates:
            key = next((candidate for candidate, entry in sorted(aggregates.items())
                        if entry.get("descriptor_id") == descriptor), None)
        if key is not None:
            entry = dict(aggregates[key], source="measured")
            entry["channel"] = channel
            entry["tier_or_vendor"] = tier
            entry["status"] = ("FAIL" if entry["fail"] else
                               "PASS" if entry["pass"] else "SKIP")
            entry["reason"] = ("" if entry["status"] != "SKIP"
                               else entry.get("reason")
                               or "every row is SKIP-with-reason")
            rows.append(entry)
            seen.add(key)
        else:
            rows.append({
                "lane": "host",
                "channel": channel,
                "tier_or_vendor": tier,
                "cases": 0,
                "pass": 0,
                "fail": 0,
                "skip": 0,
                "latency": {"p50_ms": na("not run in this report"),
                            "p95_ms": na("not run in this report"),
                            "throughput_images_per_s": na("not run in this report")},
                "quality": na("not run in this report"),
                "score_source": None,
                "status": "SKIP",
                "reason": "not run in this report",
                "source": "matrix",
            })
            seen.add(key)
    for key, entry in sorted(aggregates.items()):
        if key not in seen:
            measured = dict(entry, source="measured")
            measured["status"] = ("FAIL" if measured["fail"] else
                                  "PASS" if measured["pass"] else "SKIP")
            measured["reason"] = ("" if measured["status"] != "SKIP"
                                  else entry.get("reason")
                                  or "every row is SKIP-with-reason")
            rows.append(measured)
    return {"rows": rows}


def _is_medical(name: str | None) -> bool:
    if not isinstance(name, str):
        return False
    lowered = name.lower()
    return any(marker in lowered for marker in MEDICAL_MARKERS)


def _lane_status(rows: list[dict]) -> dict:
    if not rows:
        return {"status": "SKIP", "reason": "no rows"}
    if any(row["status"] == "FAIL" for row in rows):
        return {"status": "FAIL",
                "reason": f"{sum(1 for row in rows if row['status'] == 'FAIL')} failing rows"}
    if any(row["status"] == "PASS" for row in rows):
        return {"status": "PASS", "reason": ""}
    return {"status": "SKIP", "reason": "every row is SKIP-with-reason"}


def _sdk_version() -> str | None:
    version_file = SDK_ROOT / "VERSION"
    if not version_file.is_file():
        return None
    text = version_file.read_text(encoding="utf-8").strip()
    return text or None


def _git_sha() -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(SDK_ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def _parse_pins(specs: list[str], sdk_version: str | None, git_sha: str | None,
                device_kind: str, device_id: str) -> dict:
    pins = {
        "sdk_version": sdk_version,
        "git_sha": git_sha,
        "platform": {"os": platform.system().lower(),
                     "arch": platform.machine().lower()},
        "device": {"kind": device_kind, "id": device_id},
        "engine": {},
        "models": {},
        "vendors": {},
        "extra": {},
    }
    for spec in specs:
        if "=" not in spec:
            raise ReportError(f"--pin must be GROUP.NAME=VALUE, got {spec!r}")
        key, value = spec.split("=", 1)
        if not key or not value:
            raise ReportError(f"--pin must be GROUP.NAME=VALUE, got {spec!r}")
        if key == "sdk.version":
            pins["sdk_version"] = value
        elif key == "git.sha":
            pins["git_sha"] = value
        elif "." in key:
            group, name = key.split(".", 1)
            bucket = pins.get(group)
            if not isinstance(bucket, dict):
                bucket = pins["extra"].setdefault(group, {})
            bucket[name] = value
        else:
            pins["extra"][key] = value
    pins["missing"] = sorted(
        key for key, value in (
            ("sdk_version", pins["sdk_version"]),
            ("git_sha", pins["git_sha"]),
        ) if value is None)
    return pins


def _policy(path: Path | None) -> dict:
    if path is None:
        return {"status": na("no selection policy"), "policy_version": None}
    if not Path(path).is_file():
        raise ReportError(f"selection policy not found: {path}")
    data = _read_json(Path(path), "selection policy")
    for key in ("policy_version", "effective_date", "owner"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ReportError(f"selection policy: {key} must be a non-empty string")
    return {"status": "loaded", "path": Path(path).name,
            "policy_version": data["policy_version"],
            "effective_date": data["effective_date"],
            "owner": data["owner"],
            "profiles": data.get("profiles", [])}


def _facade_catalog() -> list[dict]:
    """Load the public facade catalog without hardcoding descriptor ids."""
    python_wrapper = SDK_ROOT / "wrappers" / "python"
    if str(python_wrapper) not in sys.path:
        sys.path.insert(0, str(python_wrapper))
    try:
        from kylin_ocr import facade
        return [dataclasses.asdict(descriptor) for descriptor in facade.catalog()]
    except Exception as exc:
        raise ReportError(
            f"cannot load facade catalog ({exc}); pass --catalog <json>") from exc


def build_report(*, conformance: dict | None = None, device: dict | None = None,
                 pins: dict, catalog: list[dict],
                 catalog_source: str = "injected", dataset: dict | None = None,
                 scores: dict | None = None, policy: dict | None = None,
                 run_id: str | None = None, generated_at: str | None = None,
                 trigger: str = "local-manual", operator: str = "") -> dict:
    scores = scores or {}
    pins = dict(pins)
    required_rows = _required_rows(catalog)
    catalog_ids = set(_descriptor_ids(required_rows))
    pins["missing"] = sorted(
        key for key in ("sdk_version", "git_sha") if pins.get(key) is None)
    if dataset is not None and not isinstance(dataset, dict):
        raise ReportError("the conformance dataset block must be a JSON object")
    coverage = (conformance or {}).get("dataset_coverage")
    if coverage is not None and not isinstance(coverage, dict):
        raise ReportError("conformance dataset_coverage must be a JSON object")
    if isinstance(dataset, dict) and not isinstance(dataset.get("warnings", []), list):
        raise ReportError("dataset warnings must be a list")
    fixtures = _fixtures_of(conformance, device)
    if not fixtures:
        raise ReportError("a benchmark report needs at least one fixture")
    case_set_id = (conformance or {}).get("cases") \
        or (device or {}).get("cases") or "ALL"
    if not isinstance(case_set_id, str):
        case_set_id = str(case_set_id)
    case_set = {"id": case_set_id, "fixtures": fixtures}
    case_set["sha256"] = _sha256_text(_canonical(fixtures))

    rows = _conformance_rows(conformance) + _device_rows(device)
    if not rows:
        raise ReportError(
            "no measured rows: a report with only the required matrix would contain no data")
    for row in rows:
        if row["status"] not in STATUSES:
            row["reason"] = row["reason"] or f"unknown status {row['status']!r}"
            row["status"] = "FAIL"
        descriptor_id = row.get("descriptor_id")
        if descriptor_id and descriptor_id not in catalog_ids:
            raise ReportError(
                f"measured descriptor {descriptor_id} is not in facade catalog")
    rows.sort(key=lambda row: (row["lane"], row["channel"],
                               row["tier_or_vendor"], str(row["case"])))

    medical = [row for row in rows
               if row["lane"] == "on-device" and _is_medical(row["case"])]
    non_medical = [row for row in rows
                   if row["lane"] == "on-device" and not _is_medical(row["case"])]
    # The medical on-device population is not comparable with the synthetic
    # set, so it is never folded into the comparison aggregates.
    aggregates = _aggregates([row for row in rows if row not in medical], scores)
    comparison = _comparison(aggregates, required_rows)

    content_hash = _sha256_text(_canonical({
        "pins": {key: value for key, value in pins.items() if key != "missing"},
        "dataset_version": dataset.get("dataset_version") if isinstance(dataset, dict) else None,
        "case_set_sha256": case_set["sha256"],
        "rows": [{"channel": row["channel"], "tier": row["tier_or_vendor"],
                  "case": row["case"], "status": row["status"],
                  "image_sha256": row["image_sha256"],
                  "metrics": row["metrics"], "reason": row["reason"]}
                 for row in rows],
    }))
    generated_at = generated_at or datetime.now(timezone.utc) \
        .replace(microsecond=0).isoformat()
    if run_id is None:
        run_id = content_hash[:16]
    elif not run_id.endswith(content_hash[:8]):
        # An operator label is kept, but bound to the content: the same id
        # can never name two different pin/fixture/measurement sets.
        run_id = f"{run_id}-{content_hash[:8]}"

    host_rows = [row for row in rows if row["lane"] == "host"]
    device_rows = [row for row in rows if row["lane"] == "on-device"]
    dataset_block = (dict(dataset, coverage=coverage)
                     if isinstance(dataset, dict) else
                     {"status": na("no approved dataset")})
    policy_block = policy or {"status": na("no selection policy"),
                              "policy_version": None}
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "timestamp": generated_at,
        "generated_at": generated_at,
        "trigger": trigger,
        "operator": operator,
        "content_hash": content_hash,
        "sdk_version": pins["sdk_version"],
        "git_sha": pins["git_sha"],
        "engine_versions": pins["engine"],
        "platform": pins["platform"],
        "device": pins["device"],
        "case_set": case_set,
        "case_set_id": case_set["id"],
        "case_set_sha256": case_set["sha256"],
        "catalog": {
            "source": catalog_source,
            "descriptor_ids": _descriptor_ids(required_rows),
            "required_rows": [{"lane": "host", "channel": channel,
                               "tier_or_vendor": tier}
                              for channel, tier in required_rows],
        },
        "pins": pins,
        "dataset": dataset_block,
        "policy": policy_block,
        "selection_policy_version": policy_block.get("policy_version"),
        "lanes": [
            {"lane": "host", "source": "conformance", **_lane_status(host_rows)},
            {"lane": "on-device", "source": "device-harness",
             **_lane_status(device_rows)},
        ],
        "results": rows,
        "aggregates": aggregates,
        "comparison": comparison,
        "on_device_medical": {
            "comparable_with_synthetic": False,
            "reason": ("the medical on-device fixtures are a separate population; "
                       "their CER/latency is not comparable with synthetic cases"),
            "rows": medical,
        },
        "on_device_other": non_medical,
        "legend": {
            "n/a": "not measured; the parenthesised reason says why",
            "SKIP": "not a PASS; no result is implied",
            "raw": "the consumer-visible quality profile (normalized is diagnostic)",
        },
    }
    assert_no_secrets(report)
    return report


def render_markdown(report: dict) -> str:
    pins = report["pins"]
    lines = [f"# KylinOCR benchmark report — `{report['run_id']}`", ""]
    lines += [
        f"- Generated: `{report['generated_at']}`",
        f"- Trigger: `{report['trigger']}`",
        f"- Operator: `{report['operator'] or 'n/a (not set)'}`",
        f"- Content hash: `{report['content_hash']}`",
        f"- Case set: `{report['case_set']['id']}` "
        f"(`{report['case_set']['sha256']}`)",
    ]
    lines += ["", "## Pinned provenance", "",
              "| Pin | Value |", "|---|---|",
              f"| SDK | {pins['sdk_version'] or 'n/a (not pinned)'} |",
              f"| git sha | {pins['git_sha'] or 'n/a (not pinned)'} |",
              f"| Platform | {pins['platform']['os']}/{pins['platform']['arch']} |",
              f"| Device | {pins['device']['kind']}/{pins['device']['id']} |"]
    for group in ("engine", "models", "vendors"):
        for name in sorted(pins.get(group, {})):
            lines.append(f"| {group}.{name} | {pins[group][name]} |")
    for name in sorted(pins.get("extra", {})):
        entry = pins["extra"][name]
        if isinstance(entry, dict):
            for sub in sorted(entry):
                lines.append(f"| {name}.{sub} | {entry[sub]} |")
        else:
            lines.append(f"| {name} | {entry} |")
    if pins["missing"]:
        lines += ["", f"Missing pins: {', '.join(pins['missing'])} "
                  "(the run is not decision-grade until pinned)."]

    dataset = report["dataset"]
    lines += ["", "## Dataset", ""]
    if isinstance(dataset, dict) and dataset.get("dataset_version"):
        coverage = dataset.get("coverage") or {}
        lines += [
            f"- Version: `{dataset['dataset_version']}`",
            f"- Reference engine: `{dataset.get('engine_version', 'n/a (not recorded)')}`",
            f"- Approved labels: {dataset.get('approved_count', 'n/a (not recorded)')} "
            f"/ {dataset.get('image_count', 'n/a (not recorded)')} pages",
            f"- Coverage of this run: {coverage.get('covered', 'n/a')} "
            f"/ {coverage.get('selected', 'n/a')} selected fixtures",
        ]
        for warning in dataset.get("warnings", []):
            lines.append(f"- Warning: {warning}")
    else:
        lines.append(f"- {dataset.get('status', na('no approved dataset'))}")

    lines += ["", "## Lane status", "", "| Lane | Status | Reason |", "|---|---|---|"]
    for lane in report["lanes"]:
        lines.append(f"| {lane['lane']} | {lane['status']} | {lane['reason'] or '-'} |")

    lines += ["", "## Comparison (all lanes)", "",
              "| Lane | Channel | Tier / vendor | Cases | PASS | FAIL | SKIP "
              "| p50 | p95 | throughput (img/s) | raw quality |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in report["comparison"]["rows"]:
        latency = row["latency"]
        quality = row["quality"]
        quality_text = (", ".join(f"{k}={v}" for k, v in sorted(quality.items()))
                        if isinstance(quality, dict) else str(quality))
        lines.append(
            f"| {row['lane']} | {row['channel']} | {row['tier_or_vendor'] or '-'} "
            f"| {row['cases']} | {row['pass']} | {row['fail']} | {row['skip']} "
            f"| {latency['p50_ms']} | {latency['p95_ms']} "
            f"| {latency['throughput_images_per_s']} | {quality_text} |")

    medical = report["on_device_medical"]
    lines += ["", "## On-device medical fixtures (not comparable)", "",
              f"{medical['reason']}.", ""]
    if medical["rows"]:
        lines += ["| Device lane | Case | Status | Blocks | Latency | Reason |",
                  "|---|---|---|---|---|---|"]
        for row in medical["rows"]:
            lines.append(
                f"| {row['channel']} | {row['case']} | {row['status']} "
                f"| {row['blocks'] if row['blocks'] is not None else na('no block count')} "
                f"| {row['latency_ms'] if row['latency_ms'] is not None else na('no latency')} "
                f"| {row['reason'] or '-'} |")
    else:
        lines.append(f"- {na('no on-device medical rows')}")

    failures = [row for row in report["results"] if row["status"] == "FAIL"]
    lines += ["", "## Failures", ""]
    if failures:
        lines += ["| Lane | Channel | Case | Reason |", "|---|---|---|---|"]
        for row in failures:
            lines.append(f"| {row['lane']} | {row['channel']} | {row['case']} "
                         f"| {row['reason'] or '-'} |")
    else:
        lines.append("- none")

    lines += ["", "## Legend", ""]
    for key in sorted(report["legend"]):
        lines.append(f"- `{key}`: {report['legend'][key]}")
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict, output_dir: Path | None = None) -> Path:
    output_dir = Path(output_dir) if output_dir is not None else (
        Path(tempfile.gettempdir()) / "KylinOCR" / "benchmark")
    output_dir = output_dir / report["run_id"]
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        # Render first: a render failure must not leave a half-written report.
        markdown = render_markdown(report)
        (output_dir / "benchmark-report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True,
                       allow_nan=False) + "\n", encoding="utf-8")
        (output_dir / "benchmark-report.md").write_text(markdown, encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise ReportError(f"cannot write the report: {exc}") from exc
    return output_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conformance", type=Path, default=None)
    parser.add_argument("--device", type=Path, default=None)
    parser.add_argument("--score", action="append", default=[],
                        metavar="CHANNEL[:TIER]=PATH")
    parser.add_argument("--pin", action="append", default=[],
                        metavar="GROUP.NAME=VALUE")
    parser.add_argument("--policy", type=Path, default=None,
                        help="selection_policy.json (default: wrappers/dart/config)")
    parser.add_argument("--catalog", type=Path, default=None,
                        help="facade catalog JSON (default: facade.catalog())")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--generated-at", default=None,
                        help="ISO-8601 instant (tests pin it for determinism)")
    parser.add_argument("--trigger", default="local-manual",
                        choices=("local-manual", "ci-mock"))
    parser.add_argument("--operator", default="")
    parser.add_argument("--device-kind", default="simulator",
                        choices=("simulator", "emulator", "tethered"))
    parser.add_argument("--device-id", default="")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--print", dest="print_json", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.conformance is None and args.device is None:
            raise ReportError("nothing to report: pass --conformance and/or --device")
        conformance = _read_json(args.conformance, "conformance report") \
            if args.conformance else None
        device = _read_json(args.device, "device report") if args.device else None
        if args.catalog:
            catalog = _read_catalog_json(args.catalog)
            catalog_source = str(args.catalog)
        else:
            catalog = _facade_catalog()
            catalog_source = "facade.catalog()"
        pins = _parse_pins(args.pin, _sdk_version(), _git_sha(),
                           args.device_kind, args.device_id)
        scores, score_dataset_version = _score_entries(args.score)
        policy_path = args.policy or (SDK_ROOT / "wrappers" / "dart" / "config"
                                      / "selection_policy.json")
        # An explicit --policy that does not exist is an operator error; an
        # absent default simply records that no policy was loaded.
        policy = (_policy(policy_path) if args.policy
                  else _policy(policy_path if policy_path.is_file() else None))
        dataset = (conformance or {}).get("dataset")
        if (isinstance(dataset, dict) and dataset.get("dataset_version")
                and score_dataset_version
                and dataset["dataset_version"] != score_dataset_version):
            raise ReportError(
                "the score was produced from a different dataset version "
                f"({score_dataset_version}) than the report ({dataset['dataset_version']})")
        report = build_report(
            conformance=conformance, device=device, pins=pins, catalog=catalog,
            catalog_source=catalog_source, dataset=dataset, scores=scores,
            policy=policy, run_id=args.run_id, generated_at=args.generated_at,
            trigger=args.trigger, operator=args.operator)
    except ReportError as exc:
        print(f"benchmark report failed: {exc}", file=sys.stderr)
        return 1

    try:
        output = write_report(report, args.output_dir)
    except ReportError as exc:
        print(f"benchmark report failed: {exc}", file=sys.stderr)
        return 1
    print(output)
    if args.print_json:
        print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True,
                         allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
