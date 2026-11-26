#!/usr/bin/env python3
"""Approved labeled-dataset intake for the benchmark (AC-16, benchmark doc §5.1).

The SDK never produces, reviews or approves labels. It consumes the self-contained
export written by the `ocr_label` producer (de-identified images + approved
`.label.json` sidecars + `dataset.manifest.json`, schema `1.0`) and fails fast on
anything that would make a benchmark result untraceable:

  * a missing / wrong-schema / inconsistent manifest;
  * a declared count that does not match the entries actually listed;
  * a label that is not `approved` while `--require-approved` is on;
  * an image whose bytes do not match its `page_image_sha256`, or an image that
    is missing from the export;
  * mixed label sources, a raw auto candidate smuggled into the manifest, an
    approved label without reviewer provenance, or one fixture listed twice.

Legacy `test/core/testfiles/performance/*.txt` labels are never consumed: they carry no
reviewer metadata, so they are reported as `legacy/unaudited` and excluded.

Scoring is delegated to the producer's own `score_ocr.py --require-approved`
(never a second CER implementation); only its `summary.raw` profile is returned,
because the `normalized` profile is an internal diagnostic (AC-16).

Usage:
  python3 test/runners/dataset_intake.py --manifest "$TMPDIR/KylinOCR/dataset/dataset.manifest.json"
  python3 test/runners/dataset_intake.py --manifest ... --scorer path/to/score_ocr.py \
      --hypothesis-dir "$TMPDIR/KylinOCR/hypotheses/system" --suffix .kylinocr.txt
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]

SCHEMA_VERSION = "1.0"
LABEL_SUFFIX = ".label.json"
STATUS_APPROVED = "approved"
REVIEW_STATUSES = ("pending", "approved", "rejected")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class DatasetError(RuntimeError):
    """The dataset cannot be used for a benchmark run (fail fast)."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_str(entry: dict, key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise DatasetError(f"{where}: {key} must be a non-empty string")
    return value


def _require_count(manifest: dict, key: str) -> int:
    value = manifest.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise DatasetError(f"manifest: {key} must be a non-negative integer")
    return value


def _require_bare_name(name: str, where: str) -> None:
    """The export is self-contained: names are bare files in its own folder."""
    if (not name or name in (".", "..") or os.path.isabs(name)
            or "/" in name or "\\" in name or Path(name).name != name):
        raise DatasetError(
            f"{where}: {name!r} must be a bare file name inside the export")


def _is_iso_time(value: str) -> bool:
    # `Z` is only accepted by fromisoformat on Python 3.11+; normalise it.
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


@dataclass
class Label:
    label_file: str
    base: str
    page_images: list[str]
    page_image_sha256: dict[str, str]
    text: str
    review_status: str
    reviewer: str
    review_time: str
    source: str

    @property
    def approved(self) -> bool:
        return self.review_status == STATUS_APPROVED

    @property
    def gt_source(self) -> str:
        return f"ocr_label:{self.review_status}"


@dataclass
class Dataset:
    manifest_path: Path
    root: Path
    dataset_version: str
    engine_version: str
    source: str
    generated_at: str
    image_count: int
    approved_count: int
    labels: list[Label]
    warnings: list[str] = field(default_factory=list)

    def approved_labels(self) -> list[Label]:
        return [label for label in self.labels if label.approved]

    def by_image(self) -> dict[str, Label]:
        mapping: dict[str, Label] = {}
        for label in self.labels:
            for name in label.page_images:
                mapping[name] = label
        return mapping

    def as_dict(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "manifest": self.manifest_path.name,
            "dataset_version": self.dataset_version,
            "engine_version": self.engine_version,
            "source": self.source,
            "generated_at": self.generated_at,
            "image_count": self.image_count,
            "approved_count": self.approved_count,
            "labels": [
                {
                    "label_file": label.label_file,
                    "base": label.base,
                    "page_images": list(label.page_images),
                    "page_image_sha256": dict(label.page_image_sha256),
                    "review_status": label.review_status,
                    "reviewer": label.reviewer,
                    "review_time": label.review_time,
                    "gt_source": label.gt_source,
                }
                for label in self.labels
            ],
            "warnings": list(self.warnings),
        }


def _parse_label(entry: object, index: int, manifest_source: str) -> Label:
    where = f"labels[{index}]"
    if not isinstance(entry, dict):
        raise DatasetError(f"{where}: must be a JSON object")

    label_file = _require_str(entry, "label_file", where)
    if not label_file.endswith(LABEL_SUFFIX):
        raise DatasetError(f"{where}: label_file must end with {LABEL_SUFFIX}")
    _require_bare_name(label_file, where)
    base = label_file[: -len(LABEL_SUFFIX)]

    candidates = [key for key in entry if "candidate" in key.lower()]
    if candidates:
        raise DatasetError(
            f"{where}: raw auto candidates must stay out of the manifest "
            f"({', '.join(sorted(candidates))}); only reviewed label_text is consumed")

    pages = entry.get("page_images")
    if not isinstance(pages, list) or not pages:
        raise DatasetError(f"{where}: page_images must be a non-empty list")
    if not all(isinstance(name, str) and name for name in pages):
        raise DatasetError(f"{where}: page_images must contain non-empty file names")
    for name in pages:
        _require_bare_name(name, f"{where}.page_images")
    if len(set(pages)) != len(pages):
        raise DatasetError(f"{where}: page_images contains a duplicate file name")

    digests = entry.get("page_image_sha256")
    if not isinstance(digests, dict):
        raise DatasetError(f"{where}: page_image_sha256 must be an object")
    for name in pages:
        digest = digests.get(name)
        if not isinstance(digest, str) or not _HEX64.match(digest):
            raise DatasetError(
                f"{where}: page_image_sha256[{name!r}] must be a lowercase sha256 digest")

    text = entry.get("label_text")
    if not isinstance(text, str):
        raise DatasetError(f"{where}: label_text must be a string")

    status = entry.get("review_status")
    if status not in REVIEW_STATUSES:
        raise DatasetError(f"{where}: review_status must be one of {REVIEW_STATUSES}")

    source = _require_str(entry, "source", where)
    if manifest_source and source != manifest_source:
        raise DatasetError(
            f"{where}: source {source!r} differs from the manifest source "
            f"{manifest_source!r} (mixed sources are not a valid dataset)")

    reviewer = entry.get("reviewer", "")
    review_time = entry.get("review_time", "")
    if status == STATUS_APPROVED:
        if not isinstance(reviewer, str) or not reviewer.strip():
            raise DatasetError(f"{where}: an approved label requires a reviewer")
        if not isinstance(review_time, str) or not _is_iso_time(review_time):
            raise DatasetError(
                f"{where}: an approved label requires an ISO-8601 review_time")

    return Label(
        label_file=label_file,
        base=base,
        page_images=list(pages),
        page_image_sha256={name: str(digests[name]) for name in pages},
        text=text,
        review_status=status,
        reviewer=reviewer if isinstance(reviewer, str) else "",
        review_time=review_time if isinstance(review_time, str) else "",
        source=source,
    )


def load_dataset(manifest_path: Path, images_dir: Path | None = None,
                 require_approved: bool = True) -> Dataset:
    """Validate the producer's export and return its approved labels."""
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        raise DatasetError(f"dataset manifest not found: {manifest_path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"cannot read dataset manifest: {exc}") from exc
    if not isinstance(manifest, dict):
        raise DatasetError("dataset manifest must be a JSON object")

    schema = _require_str(manifest, "schema_version", "manifest")
    if schema != SCHEMA_VERSION:
        raise DatasetError(
            f"manifest: schema_version must be {SCHEMA_VERSION}, got {schema!r}")

    dataset_version = _require_str(manifest, "dataset_version", "manifest")
    engine_version = _require_str(manifest, "engine_version", "manifest")
    source = _require_str(manifest, "source", "manifest")
    generated_at = _require_str(manifest, "generated_at", "manifest")
    if not _is_iso_time(generated_at):
        raise DatasetError("manifest: generated_at must be ISO-8601")

    entries = manifest.get("labels")
    if not isinstance(entries, list) or not entries:
        raise DatasetError("manifest: labels must be a non-empty list")

    labels: list[Label] = []
    bases: set[str] = set()
    for index, entry in enumerate(entries):
        label = _parse_label(entry, index, source)
        if label.base in bases:
            raise DatasetError(f"labels[{index}]: duplicate label base {label.base!r}")
        bases.add(label.base)
        labels.append(label)

    image_count = _require_count(manifest, "image_count")
    approved_count = _require_count(manifest, "approved_count")
    computed_pages = sum(len(label.page_images) for label in labels)
    computed_approved = sum(1 for label in labels if label.approved)
    if image_count != computed_pages:
        raise DatasetError(
            f"manifest: image_count {image_count} does not match the "
            f"{computed_pages} listed page images")
    if approved_count != computed_approved:
        raise DatasetError(
            f"manifest: approved_count {approved_count} does not match the "
            f"{computed_approved} approved labels")

    seen_images: dict[str, str] = {}
    for label in labels:
        for name in label.page_images:
            if name in seen_images:
                raise DatasetError(
                    f"fixture {name!r} is listed by both {seen_images[name]!r} "
                    f"and {label.base!r}; one fixture may belong to one case only")
            seen_images[name] = label.base

    warnings: list[str] = []
    export_root = manifest_path.parent
    root = Path(images_dir) if images_dir is not None else export_root

    if not root.is_dir():
        raise DatasetError(f"dataset image folder not found: {root}")
    if (path_inside_repo(manifest_path) or path_inside_repo(export_root)
            or path_inside_repo(root)):
        raise DatasetError(
            "the approved export must live outside the repo "
            f"(runtime artifacts only): {root}")

    digests_by_bytes: dict[str, str] = {}
    for name, base in sorted(seen_images.items()):
        path = root / name
        if not path.is_file():
            raise DatasetError(f"dataset image not found: {path}")
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            raise DatasetError(f"unsupported dataset image: {path.suffix} ({name})")
        owner = next(label for label in labels if base == label.base)
        expected = owner.page_image_sha256[name]
        actual = _sha256_file(path)
        if actual != expected:
            raise DatasetError(
                f"{name}: image_sha256 mismatch (manifest {expected}, actual {actual})")
        if actual in digests_by_bytes:
            raise DatasetError(
                f"{name} is byte-identical to {digests_by_bytes[actual]}; "
                "duplicate pages leak between benchmark cases")
        digests_by_bytes[actual] = name

    for image in sorted(export_root.iterdir()):
        if image.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        legacy = image.with_suffix(".txt")
        if legacy.is_file():
            warnings.append(f"{legacy.name}: legacy/unaudited label ignored")

    excluded = [label.label_file for label in labels if not label.approved]
    if excluded and require_approved:
        raise DatasetError(
            "every label must be approved under --require-approved; not approved: "
            + ", ".join(sorted(excluded)))
    for label_file in sorted(excluded):
        warnings.append(f"{label_file}: unapproved label excluded from GT")

    approved = [label for label in labels if label.approved]
    if not approved:
        raise DatasetError("dataset has no approved labels")
    for label in approved:
        if not label.text.strip():
            raise DatasetError(f"{label.label_file}: approved label has empty GT text")
        _verify_sidecar(label, export_root)

    return Dataset(
        manifest_path=manifest_path,
        root=root,
        dataset_version=dataset_version,
        engine_version=engine_version,
        source=source,
        generated_at=generated_at,
        image_count=image_count,
        approved_count=approved_count,
        labels=approved,
        warnings=sorted(warnings),
    )


def _verify_sidecar(label: Label, root: Path) -> None:
    """The manifest and the `.label.json` sidecar must agree (no drifted export)."""
    path = root / label.label_file
    if not path.is_file():
        raise DatasetError(f"label sidecar not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"{label.label_file}: cannot read sidecar: {exc}") from exc
    if not isinstance(data, dict):
        raise DatasetError(f"{label.label_file}: sidecar must be a JSON object")
    expected = {
        "schema_version": SCHEMA_VERSION,
        "label_text": label.text,
        "review_status": label.review_status,
        "source": label.source,
        "reviewer": label.reviewer,
        "review_time": label.review_time,
    }
    for key, value in expected.items():
        if data.get(key) != value:
            raise DatasetError(
                f"{label.label_file}: sidecar {key} does not match the manifest")
    pages = data.get("page_images")
    if pages is None:
        pages = [data.get("image_name")]
    if not isinstance(pages, list) or pages != label.page_images:
        raise DatasetError(
            f"{label.label_file}: sidecar page_images do not match the manifest")


def score(dataset: Dataset, hypothesis_dir: Path, scorer: Path,
          suffix: str = ".kylinocr.txt") -> dict:
    """Score hypotheses with the producer's `score_ocr.py`; return `summary.raw`."""
    scorer = Path(scorer)
    if not scorer.is_file():
        raise DatasetError(f"score_ocr.py not found: {scorer}")
    hypothesis_dir = Path(hypothesis_dir)
    if not hypothesis_dir.is_dir():
        raise DatasetError(f"hypothesis folder not found: {hypothesis_dir}")

    with tempfile.TemporaryDirectory(prefix="kylin-score-") as tmp:
        report_path = Path(tmp) / "score.json"
        argv = [
            sys.executable, str(scorer),
            "--input", str(dataset.root),
            "--output", str(dataset.root),
            "--hypothesis-dir", str(hypothesis_dir),
            "--hypothesis-suffix", suffix,
            "--json-out", str(report_path),
            "--require-approved",
        ]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DatasetError(f"cannot run the scorer: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            raise DatasetError(
                f"score_ocr failed (exit {proc.returncode}): "
                + (" | ".join(detail[-3:]) if detail else "no output"))
        if not report_path.is_file():
            raise DatasetError("score_ocr wrote no JSON report")
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DatasetError(f"score_ocr wrote an unreadable report: {exc}") from exc

    raw = (report.get("summary") or {}).get("raw")
    if not isinstance(raw, dict):
        raise DatasetError("score_ocr report has no summary.raw")
    return {
        "schema_version": report.get("schema_version"),
        "dataset_version": dataset.dataset_version,
        "labels_scored": report.get("labels_scored"),
        "labels_skipped": report.get("labels_skipped", []),
        "hypothesis_suffix": suffix,
        "summary": {"raw": raw},
    }


def path_inside_repo(path: Path) -> bool:
    """Repository-descendant check hardened against `..`, symlinks and
    case-variant spellings on a case-insensitive filesystem."""
    target = os.path.realpath(str(Path(path).expanduser()))
    root = os.path.realpath(str(SDK_ROOT))
    target_parts = [part.casefold() for part in Path(target).parts]
    root_parts = [part.casefold() for part in Path(root).parts]
    return target_parts[:len(root_parts)] == root_parts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--images", type=Path, default=None,
                        help="image folder (default: the manifest's folder)")
    parser.add_argument("--allow-non-approved", action="store_true",
                        help="drop non-approved labels instead of failing")
    parser.add_argument("--score", action="store_true",
                        help="delegate scoring to score_ocr.py")
    parser.add_argument("--scorer", type=Path, default=None)
    parser.add_argument("--hypothesis-dir", type=Path, default=None)
    parser.add_argument("--suffix", default=".kylinocr.txt")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        dataset = load_dataset(args.manifest, args.images,
                               require_approved=not args.allow_non_approved)
        payload: dict = {"dataset": dataset.as_dict()}
        if args.score:
            if args.scorer is None or args.hypothesis_dir is None:
                raise DatasetError("--score needs --scorer and --hypothesis-dir")
            payload["score"] = score(
                dataset, args.hypothesis_dir, args.scorer, suffix=args.suffix)
    except DatasetError as exc:
        print(f"dataset intake failed: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if args.json_out is not None:
        if path_inside_repo(args.json_out):
            print(f"refusing to write runtime artifacts inside the repo: {args.json_out}",
                  file=sys.stderr)
            return 1
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
        print(json.dumps({
            "dataset_version": dataset.dataset_version,
            "approved_count": dataset.approved_count,
            "image_count": dataset.image_count,
        }))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
