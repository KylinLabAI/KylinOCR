#!/usr/bin/env python3
"""Score OCR hypotheses against an approved KylinOCR dataset manifest.

KylinOCR owns this scorer. It reads the committed `dataset.manifest.json` and
`{base}.label.json` sidecars directly; the dataset producer is not a runtime
dependency. Only `label_text` from `review_status: approved` labels is ground
truth. `summary.raw` is the release-report metric; `summary.normalized` is a
diagnostic profile that removes spaces adjacent to CJK characters.

Usage:
  python3 test/runners/score_ocr.py \
    --input test/core/testfiles/performance \
    --label-dir test/core/testfiles/performance \
    --hypothesis-dir <dir> --hypothesis-suffix .<descriptor>.txt \
    --require-approved --json-out <score-dir>/<type>--<implementation>.json

`--output` is accepted as an alias for `--label-dir` for dataset_intake's
scorer protocol.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = "1.0"
LABEL_SUFFIX = ".label.json"
CJK_CLASS = "\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef"
WORD_PATTERN = re.compile(r"[A-Za-z0-9]+(?:['\u2019-][A-Za-z0-9]+)*")
BARCODE_PREFIX = "[BARCODE:"


def strip_barcode_block(text):
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line.startswith(BARCODE_PREFIX):
            end = index - 1 if index > 0 and not lines[index - 1].strip() else index
            return "\n".join(lines[:end])
    return text


def normalize_profile_v1(text):
    lines = []
    for line in text.split("\n"):
        line = re.sub(rf"[ \t]+(?=[{CJK_CLASS}])", "", line)
        line = re.sub(rf"(?<=[{CJK_CLASS}])[ \t]+", "", line)
        lines.append(line)
    return "\n".join(lines)


def edit_distance(source, target):
    if len(source) < len(target):
        source, target = target, source
    previous = list(range(len(target) + 1))
    for row, source_char in enumerate(source, 1):
        current = [row]
        for column, target_char in enumerate(target, 1):
            current.append(min(
                previous[column] + 1,
                current[column - 1] + 1,
                previous[column - 1] + (source_char != target_char),
            ))
        previous = current
    return previous[-1]


def word_error_rate(gt_text, hypothesis_text):
    gt_words = WORD_PATTERN.findall(gt_text)
    hyp_words = WORD_PATTERN.findall(hypothesis_text)
    if not gt_words:
        return None
    return edit_distance(gt_words, hyp_words) / len(gt_words)


def measure(gt_text, hypothesis_text):
    gt_length = len(gt_text)
    if gt_length == 0:
        return None
    distance = edit_distance(gt_text, hypothesis_text)
    return {
        "gt_chars": gt_length,
        "distance": distance,
        "cer": distance / gt_length,
        "accuracy": 1 - distance / gt_length,
        "wer": word_error_rate(gt_text, hypothesis_text),
    }


def aggregate(records, key):
    measured = [
        (record[key], record["gt_words_raw" if key == "raw" else "gt_words_normalized"])
        for record in records if record[key]
    ]
    total = sum(profile["gt_chars"] for profile, _ in measured)
    if total == 0:
        return None
    distance = sum(profile["distance"] for profile, _ in measured)
    wer_parts = [
        (profile["wer"], weight)
        for profile, weight in measured
        if profile["wer"] is not None
    ]
    words = sum(weight for _, weight in wer_parts)
    wer = sum(value * weight for value, weight in wer_parts) / words if words else None
    return {
        "cer": distance / total,
        "accuracy": 1 - distance / total,
        "wer": wer,
        "gt_chars": total,
    }


def read_text(path):
    return "\n".join(Path(path).read_text(encoding="utf-8-sig").splitlines())


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def label_base(label_file):
    name = str(label_file).replace("\\", "/").rsplit("/", 1)[-1]
    if not name.endswith(LABEL_SUFFIX):
        raise ValueError(f"unexpected label_file: {label_file}")
    return name[: -len(LABEL_SUFFIX)]


def load_manifest(dataset_dir):
    path = Path(dataset_dir) / "dataset.manifest.json"
    if not path.is_file():
        raise ValueError(f"dataset manifest not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported dataset schema: {data.get('schema_version')}")
    labels = data.get("labels")
    if not isinstance(labels, list) or not labels:
        raise ValueError("dataset manifest has no labels")
    return data


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="dataset root (read-only)")
    parser.add_argument("--label-dir", help="folder with .label.json sidecars")
    parser.add_argument("--output", help="alias for --label-dir")
    parser.add_argument("--hypothesis-dir", help="candidate folder (default: --input)")
    parser.add_argument("--hypothesis-suffix", required=True,
                        help="hypothesis suffix, e.g. .localAi--ppocr-v4.txt")
    parser.add_argument("--require-approved", action="store_true")
    parser.add_argument("--json-out", help="write JSON report to this path")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    dataset_dir = Path(args.input)
    label_dir = Path(args.label_dir or args.output or dataset_dir)
    hypothesis_dir = Path(args.hypothesis_dir or dataset_dir)
    for name, path in (("input", dataset_dir), ("label dir", label_dir),
                       ("hypothesis dir", hypothesis_dir)):
        if not path.is_dir():
            print(f"Error: {name} not found: {path}", file=sys.stderr)
            return 1

    try:
        manifest = load_manifest(dataset_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    records = []
    skipped = []
    for entry in manifest["labels"]:
        try:
            base = label_base(entry["label_file"])
            label_path = label_dir / Path(entry["label_file"]).name
            label = json.loads(label_path.read_text(encoding="utf-8"))
        except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"INVALID LABEL ENTRY: {exc}", file=sys.stderr)
            return 1

        status = label.get("review_status")
        if status != "approved":
            if args.require_approved:
                print(f"NOT APPROVED: {label_path.name} ({status})", file=sys.stderr)
                return 1
            skipped.append(label_path.name)
            continue

        gt_raw = "\n".join(str(label.get("label_text", "")).splitlines())
        if not gt_raw:
            print(f"EMPTY GT: {label_path.name}", file=sys.stderr)
            return 1
        if not isinstance(entry.get("page_image_sha256"), dict):
            print(f"INVALID IMAGE HASHES: {label_path.name}", file=sys.stderr)
            return 1
        for image_name, expected in entry["page_image_sha256"].items():
            image_path = dataset_dir / image_name
            if not image_path.is_file() or sha256_file(image_path) != expected:
                print(f"IMAGE HASH MISMATCH: {image_name}", file=sys.stderr)
                return 1

        hypothesis_path = hypothesis_dir / (base + args.hypothesis_suffix)
        if not hypothesis_path.is_file():
            print(f"MISSING HYPOTHESIS: {hypothesis_path.name}", file=sys.stderr)
            continue
        hypothesis_raw = strip_barcode_block(read_text(hypothesis_path))
        gt_norm = normalize_profile_v1(gt_raw)
        hypothesis_norm = normalize_profile_v1(hypothesis_raw)
        records.append({
            "label": label_path.name,
            "base": base,
            "hypothesis": hypothesis_path.name,
            "raw": measure(gt_raw, hypothesis_raw),
            "normalized": measure(gt_norm, hypothesis_norm),
            "gt_words_raw": len(WORD_PATTERN.findall(gt_raw)),
            "gt_words_normalized": len(WORD_PATTERN.findall(gt_norm)),
        })

    if not records:
        print("Error: nothing scored (no approved label with a hypothesis file).",
              file=sys.stderr)
        return 1

    report = {
        "schema_version": SCHEMA_VERSION,
        "dataset_version": manifest.get("dataset_version"),
        "hypothesis_suffix": args.hypothesis_suffix,
        "labels_scored": len(records),
        "labels_skipped": skipped,
        "summary": {
            "raw": aggregate(records, "raw"),
            "normalized": aggregate(records, "normalized"),
        },
        "per_label": records,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        output = Path(args.json_out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)

    summary = report["summary"]
    for profile in ("raw", "normalized"):
        if summary[profile]:
            wer = summary[profile]["wer"]
            rendered = "n/a" if wer is None else f"{wer:.4f}"
            print(f"{profile}: CER={summary[profile]['cer']:.4f} "
                  f"Accuracy={summary[profile]['accuracy']:.4f} WER={rendered}",
                  file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
