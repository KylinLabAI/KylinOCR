#!/usr/bin/env python3
"""Regression tests for `test/runners/dataset_intake.py` (RW-09).

The intake is the only path by which the producer's export reaches a benchmark
run, so the tests pin the fail-fast rules: a bad manifest, a count drift, a
non-approved label under `--require-approved`, a digest mismatch, a duplicated
fixture, a mixed source, a smuggled raw candidate, and legacy `.txt` labels.
Scoring is delegated to KylinOCR's own scorer: the fake scorer asserts the
`--require-approved` gate is passed and that only `summary.raw` is consumed.

    python3 test/scripts/test_dataset_intake.py
"""

import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = SDK_ROOT / "test" / "runners" / "dataset_intake.py"

SPEC = importlib.util.spec_from_file_location("dataset_intake", MODULE_PATH)
di = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = di
SPEC.loader.exec_module(di)

SOURCE = "ocr_label:rapidocr-3.3.0"
REVIEW_TIME = "2026-11-01T09:00:00+08:00"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DatasetFixture:
    def __init__(self, root: Path):
        self.root = root
        self.labels = []

    def add(self, base: str, image: str, text: str = "甲\n乙",
            status: str = "approved", data: bytes | None = None,
            reviewer: str = "reviewer-a", source: str = SOURCE,
            digest: str | None = None, extra: dict | None = None,
            pages: list[str] | None = None,
            write_sidecar: bool = True,
            sidecar_overrides: dict | None = None):
        payload = data if data is not None else base.encode("utf-8") + b"-pixels"
        (self.root / image).write_bytes(payload)
        page_images = pages or [image]
        entry = {
            "label_file": base + di.LABEL_SUFFIX,
            "image_name": image,
            "page_images": page_images,
            "page_image_sha256": {page: digest or sha(payload)
                                  for page in page_images},
            "label_text": text,
            "review_status": status,
            "reviewer": reviewer,
            "review_time": REVIEW_TIME,
            "source": source,
            "engine_version": "rapidocr-3.3.0",
        }
        if extra:
            entry.update(extra)
        self.labels.append(entry)
        if write_sidecar:
            sidecar = {
                "schema_version": di.SCHEMA_VERSION,
                "image_name": image,
                "page_images": page_images,
                "label_text": text,
                "review_status": status,
                "reviewer": reviewer,
                "review_time": REVIEW_TIME,
                "source": source,
            }
            if sidecar_overrides:
                sidecar.update(sidecar_overrides)
            (self.root / entry["label_file"]).write_text(
                json.dumps(sidecar, ensure_ascii=False), encoding="utf-8")
        return entry

    def write(self, image_count: int | None = None, approved_count: int | None = None,
              source: str = SOURCE, schema: str = di.SCHEMA_VERSION) -> Path:
        manifest = {
            "schema_version": schema,
            "dataset_version": "ds-0001-" + sha(b"fixture")[:12],
            "engine_version": "rapidocr-3.3.0",
            "source": source,
            "generated_at": REVIEW_TIME,
            "image_count": image_count if image_count is not None else sum(
                len(entry["page_images"]) for entry in self.labels),
            "approved_count": approved_count if approved_count is not None else sum(
                1 for entry in self.labels if entry["review_status"] == "approved"),
            "labels": self.labels,
        }
        path = self.root / "dataset.manifest.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return path


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylin-intake-test-"))
        self.dataset = DatasetFixture(self.tmp)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_valid(self) -> Path:
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_b", "b.jpg")
        return self.dataset.write()

    def test_valid_dataset(self):
        dataset = di.load_dataset(self.make_valid())
        self.assertEqual(dataset.dataset_version.startswith("ds-0001-"), True)
        self.assertEqual(dataset.image_count, 2)
        self.assertEqual(dataset.approved_count, 2)
        self.assertEqual(len(dataset.approved_labels()), 2)
        self.assertEqual(dataset.by_image()["a.png"].base, "case_a")
        payload = dataset.as_dict()
        self.assertEqual(
            payload["labels"][0]["gt_source"], "ocr_label:approved")
        self.assertNotIn("label_text", payload["labels"][0])

    def test_missing_manifest(self):
        with self.assertRaisesRegex(di.DatasetError, "manifest not found"):
            di.load_dataset(self.tmp / "nope.json")

    def test_wrong_schema(self):
        self.dataset.add("case_a", "a.png")
        with self.assertRaisesRegex(di.DatasetError, "schema_version"):
            di.load_dataset(self.dataset.write(schema="2.0"))

    def test_count_drift(self):
        self.dataset.add("case_a", "a.png")
        with self.assertRaisesRegex(di.DatasetError, "image_count"):
            di.load_dataset(self.dataset.write(image_count=5))

    def test_approved_count_drift(self):
        self.dataset.add("case_a", "a.png")
        with self.assertRaisesRegex(di.DatasetError, "approved_count"):
            di.load_dataset(self.dataset.write(approved_count=3))

    def test_unapproved_label_fails_strict(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_b", "b.png", status="pending")
        with self.assertRaisesRegex(di.DatasetError, "not approved"):
            di.load_dataset(self.dataset.write(), require_approved=True)

    def test_unapproved_label_dropped_when_allowed(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_b", "b.png", status="pending")
        dataset = di.load_dataset(self.dataset.write(), require_approved=False)
        self.assertEqual([label.base for label in dataset.labels], ["case_a"])
        self.assertIn("case_b.label.json: unapproved label excluded from GT",
                      dataset.warnings)
        self.assertNotIn("b.png", dataset.by_image())

    def test_digest_mismatch(self):
        self.dataset.add("case_a", "a.png", digest=sha(b"other"))
        with self.assertRaisesRegex(di.DatasetError, "image_sha256 mismatch"):
            di.load_dataset(self.dataset.write())

    def test_missing_image(self):
        self.dataset.add("case_a", "a.png")
        manifest = self.dataset.write()
        (self.tmp / "a.png").unlink()
        with self.assertRaisesRegex(di.DatasetError, "image not found"):
            di.load_dataset(manifest)

    def test_duplicate_fixture(self):
        self.dataset.add("case_a", "shared.png", data=b"same")
        self.dataset.add("case_b", "shared.png", data=b"same")
        with self.assertRaisesRegex(di.DatasetError, "one fixture may belong"):
            di.load_dataset(self.dataset.write())

    def test_mixed_source(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_b", "b.png", source="other-tool")
        with self.assertRaisesRegex(di.DatasetError, "mixed sources"):
            di.load_dataset(self.dataset.write())

    def test_raw_candidate_rejected(self):
        self.dataset.add("case_a", "a.png", extra={"candidate_text": "auto"})
        with self.assertRaisesRegex(di.DatasetError, "raw auto candidates"):
            di.load_dataset(self.dataset.write())

    def test_approved_label_needs_reviewer(self):
        self.dataset.add("case_a", "a.png", reviewer="")
        with self.assertRaisesRegex(di.DatasetError, "requires a reviewer"):
            di.load_dataset(self.dataset.write())

    def test_approved_label_needs_iso_review_time(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.labels[0]["review_time"] = "yesterday"
        with self.assertRaisesRegex(di.DatasetError, "ISO-8601"):
            di.load_dataset(self.dataset.write())

    def test_empty_approved_text(self):
        self.dataset.add("case_a", "a.png", text="")
        with self.assertRaisesRegex(di.DatasetError, "empty GT text"):
            di.load_dataset(self.dataset.write())

    def test_legacy_txt_label_ignored(self):
        self.dataset.add("case_a", "a.png")
        (self.tmp / "a.txt").write_text("legacy", encoding="utf-8")
        dataset = di.load_dataset(self.dataset.write())
        self.assertIn("a.txt: legacy/unaudited label ignored", dataset.warnings)
        self.assertEqual(dataset.labels[0].text, "甲\n乙")

    def test_no_approved_labels(self):
        self.dataset.add("case_a", "a.png", status="rejected")
        with self.assertRaises(di.DatasetError):
            di.load_dataset(self.dataset.write(), require_approved=False)

    def test_duplicate_label_base(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_a", "b.png")
        with self.assertRaisesRegex(di.DatasetError, "duplicate label base"):
            di.load_dataset(self.dataset.write())

    def test_bare_page_name_is_required(self):
        (self.tmp / "sub").mkdir()
        self.dataset.add("case_a", "sub/../a.png")
        with self.assertRaisesRegex(di.DatasetError, "bare file name"):
            di.load_dataset(self.dataset.write())

    def test_absolute_page_name_is_rejected(self):
        self.dataset.add("case_a", str(self.tmp / "abs.png"))
        with self.assertRaisesRegex(di.DatasetError, "bare file name"):
            di.load_dataset(self.dataset.write())

    def test_bare_label_file_is_required(self):
        self.dataset.add("case_a", "a.png")
        self.dataset.labels[0]["label_file"] = "sub/case_a.label.json"
        with self.assertRaisesRegex(di.DatasetError, "bare file name"):
            di.load_dataset(self.dataset.write())

    def test_malformed_digest(self):
        self.dataset.add("case_a", "a.png", digest="ABC123")
        with self.assertRaisesRegex(di.DatasetError, "lowercase sha256"):
            di.load_dataset(self.dataset.write())

    def test_timezone_less_timestamp_is_rejected(self):
        self.dataset.add("case_a", "a.png")
        path = self.dataset.write()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["generated_at"] = "2026-11-01T09:00:00"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(di.DatasetError, "ISO-8601"):
            di.load_dataset(path)

    def test_utc_z_timestamp_is_accepted(self):
        self.dataset.add("case_a", "a.png")
        path = self.dataset.write()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["generated_at"] = "2026-11-01T01:00:00Z"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(len(di.load_dataset(path).labels), 1)

    def test_byte_identical_pages_are_rejected(self):
        self.dataset.add("case_a", "a.png", data=b"same")
        self.dataset.add("case_b", "b.png", data=b"same")
        with self.assertRaisesRegex(di.DatasetError, "byte-identical"):
            di.load_dataset(self.dataset.write())

    def test_missing_required_field(self):
        self.dataset.add("case_a", "a.png")
        path = self.dataset.write()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        del manifest["generated_at"]
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(di.DatasetError, "generated_at"):
            di.load_dataset(path)

    def test_whitespace_only_text_is_empty(self):
        self.dataset.add("case_a", "a.png", text="   \n\t")
        with self.assertRaisesRegex(di.DatasetError, "empty GT text"):
            di.load_dataset(self.dataset.write())

    def test_missing_sidecar(self):
        self.dataset.add("case_a", "a.png", write_sidecar=False)
        with self.assertRaisesRegex(di.DatasetError, "sidecar not found"):
            di.load_dataset(self.dataset.write())

    def test_sidecar_drift_is_rejected(self):
        self.dataset.add("case_a", "a.png",
                         sidecar_overrides={"label_text": "tampered"})
        with self.assertRaisesRegex(di.DatasetError, "does not match"):
            di.load_dataset(self.dataset.write())

    def test_multi_page_label(self):
        (self.tmp / "p1.png").write_bytes(b"one")
        (self.tmp / "p2.png").write_bytes(b"two")
        sidecar = {
            "schema_version": di.SCHEMA_VERSION,
            "image_name": "p1.png",
            "page_images": ["p1.png", "p2.png"],
            "label_text": "多页",
            "review_status": "approved",
            "reviewer": "reviewer-a",
            "review_time": REVIEW_TIME,
            "source": SOURCE,
        }
        entry = dict(sidecar)
        entry["label_file"] = "case_a.label.json"
        entry["page_image_sha256"] = {"p1.png": sha(b"one"), "p2.png": sha(b"two")}
        self.dataset.labels.append(entry)
        (self.tmp / "case_a.label.json").write_text(
            json.dumps(sidecar, ensure_ascii=False), encoding="utf-8")
        dataset = di.load_dataset(self.dataset.write())
        self.assertEqual(dataset.image_count, 2)
        self.assertEqual(dataset.approved_count, 1)
        self.assertEqual(set(dataset.by_image()), {"p1.png", "p2.png"})

    def test_images_dir_override(self):
        self.dataset.add("case_a", "a.png")
        manifest = self.dataset.write()
        other = self.tmp / "images"
        other.mkdir()
        (other / "a.png").write_bytes((self.tmp / "a.png").read_bytes())
        (self.tmp / "a.png").unlink()
        dataset = di.load_dataset(manifest, images_dir=other,
                                  require_approved=True)
        self.assertEqual(dataset.root, other)

    def test_export_inside_repo_is_accepted(self):
        from unittest import mock
        self.dataset.add("case_a", "a.png")
        manifest = self.dataset.write()
        with mock.patch.object(di, "SDK_ROOT", self.tmp.resolve()):
            dataset = di.load_dataset(manifest)
        self.assertEqual(dataset.image_count, 1)
        self.assertEqual(dataset.approved_count, 1)


SCORER_OK = """\
import argparse, json
p = argparse.ArgumentParser()
p.add_argument("--input"); p.add_argument("--output")
p.add_argument("--hypothesis-dir"); p.add_argument("--hypothesis-suffix")
p.add_argument("--json-out"); p.add_argument("--require-approved", action="store_true")
a = p.parse_args()
assert a.require_approved, "the --require-approved gate must be passed"
assert a.hypothesis_suffix == ".kylinocr.txt"
json.dump({"schema_version": "1.0", "labels_scored": 2, "labels_skipped": [],
           "summary": {"raw": {"cer": 0.125, "accuracy": 0.875},
                       "normalized": {"cer": 0.0}}},
          open(a.json_out, "w"))
"""

SCORER_FAIL = """\
import sys
sys.stderr.write("label 3 is not approved\\n")
sys.exit(3)
"""

SCORER_EMPTY = """\
import sys
sys.exit(0)
"""

SCORER_BROKEN = """\
import sys
path = sys.argv[sys.argv.index("--json-out") + 1]
open(path, "w").write("{not-json")
"""


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylin-intake-score-"))
        self.dataset = DatasetFixture(self.tmp / "dataset")
        self.dataset.root.mkdir(parents=True)
        self.hyp = self.tmp / "hyp"
        self.hyp.mkdir()
        self.loaded = di.load_dataset(self.make_manifest())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_manifest(self) -> Path:
        self.dataset.add("case_a", "a.png")
        self.dataset.add("case_b", "b.png")
        return self.dataset.write()

    def scorer(self, text: str) -> Path:
        path = self.tmp / "score_ocr.py"
        path.write_text(text, encoding="utf-8")
        return path

    def test_delegates_and_returns_raw_only(self):
        result = di.score(self.loaded, self.hyp, self.scorer(SCORER_OK))
        self.assertEqual(result["dataset_version"], self.loaded.dataset_version)
        self.assertEqual(result["summary"], {"raw": {"cer": 0.125, "accuracy": 0.875}})
        self.assertNotIn("normalized", json.dumps(result))

    def test_nonzero_scorer_raises(self):
        with self.assertRaisesRegex(di.DatasetError, "score_ocr failed"):
            di.score(self.loaded, self.hyp, self.scorer(SCORER_FAIL))

    def test_scorer_without_report_raises(self):
        with self.assertRaisesRegex(di.DatasetError, "no JSON report"):
            di.score(self.loaded, self.hyp, self.scorer(SCORER_EMPTY))

    def test_unreadable_scorer_report_raises(self):
        with self.assertRaisesRegex(di.DatasetError, "unreadable report"):
            di.score(self.loaded, self.hyp, self.scorer(SCORER_BROKEN))

    def test_missing_scorer(self):
        with self.assertRaisesRegex(di.DatasetError, "score_ocr.py not found"):
            di.score(self.loaded, self.hyp, self.tmp / "absent.py")

    def test_missing_hypotheses(self):
        with self.assertRaisesRegex(di.DatasetError, "hypothesis folder"):
            di.score(self.loaded, self.tmp / "absent", self.scorer(SCORER_OK))


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kylin-intake-cli-"))
        self.dataset = DatasetFixture(self.tmp)
        self.dataset.add("case_a", "a.png")
        self.manifest = self.dataset.write()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cli_prints_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = di.main(["--manifest", str(self.manifest)])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["dataset"]["approved_count"], 1)

    def test_cli_failure_exit(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = di.main(["--manifest", str(self.tmp / "absent.json")])
        self.assertEqual(code, 1)
        self.assertIn("dataset intake failed", err.getvalue())

    def test_cli_defaults_to_owned_scorer(self):
        from unittest import mock
        with mock.patch.object(di, "score",
                               return_value={"summary": {"raw": {}}}) as mocked_score:
            with redirect_stdout(io.StringIO()):
                code = di.main(["--manifest", str(self.manifest), "--score",
                                "--hypothesis-dir", str(self.tmp)])
        self.assertEqual(code, 0)
        self.assertEqual(mocked_score.call_args.args[2].name, "score_ocr.py")

    def test_cli_accepts_repo_output(self):
        from unittest import mock
        target = self.tmp / "in-repo" / "reports" / "intake.json"
        with mock.patch.object(di, "SDK_ROOT", self.tmp):
            with redirect_stdout(io.StringIO()):
                code = di.main(["--manifest", str(self.manifest),
                                "--json-out", str(target)])
        self.assertEqual(code, 0)
        self.assertTrue(target.is_file())

    def test_cli_writes_json_out(self):
        target = self.tmp / "out" / "intake.json"
        with redirect_stdout(io.StringIO()):
            code = di.main(["--manifest", str(self.manifest),
                            "--json-out", str(target)])
        self.assertEqual(code, 0)
        expected = json.loads(self.manifest.read_text(encoding="utf-8"))["dataset_version"]
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["dataset"]["dataset_version"], expected)


if __name__ == "__main__":
    unittest.main()
