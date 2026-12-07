#!/usr/bin/env python3
"""Assemble validated evidence into the store benchmark review bundle (TODO-033).

One entry point from a clean checkout: point ``--evidence-dir`` at a directory
holding caller-collected evidence, get back ``benchmark-report.json``,
``benchmark-report.md`` and a ``review-summary.md`` in the caller-selected
output directory. Human work becomes report review, not report assembly.

Evidence-directory contract (discovered, fail-closed):

  conformance.json      conformance runner output (``cells`` list); optional
                        when device_harness.json is present
  device_harness.json   device harness output (``results`` list); optional
                        when conformance.json is present
  score--<KEY>.json     one approved-label score per report key; <KEY> uses
                        ``%3A`` for ``:`` so the name stays portable on Windows
                        (``CHANNEL`` or ``CHANNEL:TIER``, e.g.
                        ``score--system%3Aapple-vision.json``); at least one
  pins.json             optional flat map of ``group.name`` → value pins
                        (plus optional ``sdk.version`` / ``git.sha``)

Validation is fail-closed BEFORE any output is written: missing/mixed/unreadable
evidence, credential-looking values, and shape errors stop the run; the builder
then rejects measured descriptors absent from the catalog and missing required
rows. All output goes only to the caller-selected ``--output-dir``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import benchmark_report as br

SDK_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY = SDK_ROOT / "wrappers" / "dart" / "config" / "selection_policy.json"


class EvidenceError(RuntimeError):
    """The evidence directory cannot produce a review bundle."""


def _evidence_path(evidence_dir: Path, name: str) -> Path | None:
    path = evidence_dir / name
    return path if path.is_file() else None


def _read_evidence_json(path: Path, label: str) -> dict:
    try:
        return br._read_json(path, label)
    except br.ReportError as exc:
        raise EvidenceError(str(exc)) from exc


def _check_shape(data: dict, label: str, key: str) -> None:
    if not isinstance(data.get(key), list):
        raise EvidenceError(f"{label} has no {key} list")


def _load_scores(evidence_dir: Path) -> tuple[dict, str | None]:
    specs = []
    paths = sorted(evidence_dir.glob("score--*.json"))
    if not paths:
        raise EvidenceError(
            f"no score files in {evidence_dir}: add score--<KEY>.json files "
            "(<KEY> is the report key, e.g. system%3Aapple-vision)")
    for path in paths:
        key = path.name[len("score--"):-len(".json")]
        key = key.replace("%3A", ":").replace("%3a", ":")
        if not key:
            raise EvidenceError(f"score file has an empty key: {path.name}")
        if "=" in key:
            raise EvidenceError(
                f"score file key must not contain '=': {path.name}")
        specs.append(f"{key}={path}")
    try:
        return br._score_entries(specs)
    except br.ReportError as exc:
        raise EvidenceError(str(exc)) from exc


def _consistency(conformance: dict | None, device: dict | None,
                 score_dataset_version: str | None) -> None:
    versions: dict[str, str] = {}
    dataset = (conformance or {}).get("dataset")
    if isinstance(dataset, dict) and dataset.get("dataset_version"):
        versions["conformance report"] = dataset["dataset_version"]
    if device and isinstance(device.get("dataset_version"), str) \
            and device["dataset_version"]:
        versions["device report"] = device["dataset_version"]
    if device:
        for result in device.get("results") or []:
            version = result.get("dataset_version")
            if isinstance(version, str) and version:
                versions[f"device report ({result.get('transport')})"] = version
            for case in result.get("cases") or []:
                version = case.get("dataset_version")
                if isinstance(version, str) and version:
                    versions[f"device case {case.get('case')}"] = version
    if score_dataset_version:
        versions["score files"] = score_dataset_version
    distinct = sorted(set(versions.values()))
    if len(distinct) > 1:
        detail = ", ".join(f"{source}={version}"
                           for source, version in sorted(versions.items()))
        raise EvidenceError(f"evidence mixes dataset versions: {detail}")


def load_evidence(evidence_dir: Path) -> tuple[dict | None, dict | None,
                                               dict, str | None]:
    evidence_dir = Path(evidence_dir)
    if not evidence_dir.is_dir():
        raise EvidenceError(f"evidence directory not found: {evidence_dir}")

    conformance_path = _evidence_path(evidence_dir, "conformance.json")
    device_path = _evidence_path(evidence_dir, "device_harness.json")
    if conformance_path is None and device_path is None:
        raise EvidenceError(
            f"no evidence in {evidence_dir}: add conformance.json and/or "
            "device_harness.json")

    conformance = None
    device = None
    if conformance_path is not None:
        conformance = _read_evidence_json(conformance_path, "conformance report")
        _check_shape(conformance, "conformance report", "cells")
    if device_path is not None:
        device = _read_evidence_json(device_path, "device report")
        _check_shape(device, "device report", "results")

    scores, score_dataset_version = _load_scores(evidence_dir)
    _consistency(conformance, device, score_dataset_version)

    # Credential-looking values fail closed before anything is generated.
    for label, value in (("conformance report", conformance),
                         ("device report", device),
                         ("scores", scores)):
        try:
            br.assert_no_secrets(value, label)
        except br.ReportError as exc:
            raise EvidenceError(str(exc)) from exc
    return conformance, device, scores, score_dataset_version


def load_pins(evidence_dir: Path) -> list[str]:
    path = _evidence_path(Path(evidence_dir), "pins.json")
    if path is None:
        return []
    data = _read_evidence_json(path, "pins")
    if not isinstance(data, dict):
        raise EvidenceError("pins must be a JSON object")
    specs = []
    for key, value in data.items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise EvidenceError(f"pins.{key} must be a scalar value")
        specs.append(f"{key}={value}")
    return specs


def review_summary(report: dict) -> str:
    lines = ["# Store benchmark review summary", ""]
    lines.append(f"- Run: `{report['run_id']}`")
    lines.append(f"- Trigger: `{report['trigger']}`")
    dataset = report.get("dataset") or {}
    lines.append(f"- Dataset: `{dataset.get('dataset_version', br.na('not recorded'))}`")
    lines.append(f"- Policy version: `{report.get('selection_policy_version') or br.na('none')}`")
    pins = report.get("pins") or {}
    lines.append(f"- Git SHA: `{pins.get('git_sha') or br.na('not recorded')}`")
    lines.append(f"- SDK: `{pins.get('sdk_version') or br.na('not recorded')}`")

    lines += ["", "## Measured rows", "",
              "| Lane | Channel | Tier | Status | PASS | FAIL | SKIP "
              "| p50 | p95 | CER |", "|---|---|---|---|---|---|---|---|---|---|"]
    measured = [row for row in report["comparison"]["rows"]
                if row["status"] in ("PASS", "FAIL")]
    if not measured:
        lines.append("- none")
    for row in measured:
        latency, quality = row["latency"], row["quality"]
        cer = quality.get("cer") if isinstance(quality, dict) else quality
        lines.append(
            f"| {row['lane']} | {row['channel']} | {row['tier_or_vendor'] or '-'} "
            f"| {row['status']} | {row['pass']} | {row['fail']} | {row['skip']} "
            f"| {latency['p50_ms']} | {latency['p95_ms']} | {cer} |")

    skipped = [row for row in report["comparison"]["rows"]
               if row["status"] == "SKIP"]
    lines += ["", "## SKIP-with-reason rows", ""]
    if skipped:
        for row in skipped:
            reason = row.get("reason") or "-"
            lines.append(f"- `{row['lane']}|{row['channel']}|"
                         f"{row['tier_or_vendor'] or '-'}`: {reason}")
    else:
        lines.append("- none")

    failures = [row for row in report["results"] if row["status"] == "FAIL"]
    lines += ["", "## Failed rows", ""]
    if failures:
        for row in failures:
            lines.append(f"- `{row['lane']}|{row['channel']}|{row['case']}`: "
                         f"{row['reason'] or '-'}")
    else:
        lines.append("- none")

    questions = [row.get("reason") for row in skipped if row.get("reason")]
    questions += [row.get("reason") for row in failures if row.get("reason")]
    lines += ["", "## Open questions", ""]
    if questions:
        for question in sorted(set(questions)):
            lines.append(f"- {question}")
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, required=True,
                        help="directory with conformance.json / "
                             "device_harness.json / score--*.json (use %%3A "
                             "for report-key colons) / pins.json")
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="caller-selected output directory (under the "
                             "system temp folder)")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--policy", type=Path, default=None,
                        help=f"selection_policy.json (default: {DEFAULT_POLICY})")
    parser.add_argument("--catalog", type=Path, default=None,
                        help="facade catalog JSON (default: facade.catalog())")
    parser.add_argument("--device-kind", default="simulator",
                        choices=("simulator", "emulator", "tethered"))
    parser.add_argument("--device-id", default="")
    args = parser.parse_args(argv)

    try:
        conformance, device, scores, _ = load_evidence(args.evidence_dir)
        if conformance is None and device is None:
            raise EvidenceError("nothing to report")
        pins = br._parse_pins(load_pins(args.evidence_dir),
                              br._sdk_version(), br._git_sha(),
                              args.device_kind, args.device_id)
        policy_path = args.policy or DEFAULT_POLICY
        policy = br._policy(policy_path if policy_path.is_file() else None)
        if args.catalog:
            try:
                catalog = br._read_catalog_json(args.catalog)
                catalog_source = str(args.catalog)
            except br.ReportError as exc:
                raise EvidenceError(str(exc)) from exc
        else:
            try:
                catalog = br._facade_catalog()
                catalog_source = "facade.catalog()"
            except br.ReportError as exc:
                raise EvidenceError(str(exc)) from exc
        dataset = (conformance or {}).get("dataset")
        try:
            report = br.build_report(
                conformance=conformance, device=device, pins=pins,
                catalog=catalog, catalog_source=catalog_source,
                dataset=dataset, scores=scores, policy=policy,
                run_id=args.run_id or args.evidence_dir.name,
                trigger="local-manual")
        except br.ReportError as exc:
            raise EvidenceError(str(exc)) from exc
    except EvidenceError as exc:
        print(f"review bundle failed: {exc}", file=sys.stderr)
        return 1

    try:
        summary = review_summary(report)
        output = br.write_report(report, args.output_dir)
        (output / "review-summary.md").write_text(summary, encoding="utf-8")
    except (br.ReportError, OSError, KeyError) as exc:
        print(f"review bundle failed: {exc}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
