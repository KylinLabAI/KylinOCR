"""KylinOCR-owned score_ocr.py tests on an approved dataset manifest."""

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCORER_PATH = REPO_ROOT / "test" / "runners" / "score_ocr.py"
spec = importlib.util.spec_from_file_location("kylinocr_score_ocr", SCORER_PATH)
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


class ScoreOcrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kylin-score-ocr-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dataset = self.root / "dataset"
        self.dataset.mkdir()
        image = self.dataset / "case_CW0.jpg"
        image.write_bytes(b"fake image bytes")
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        label = {
            "label_text": "姓名：XX\n检查所见：正常",
            "review_status": "approved",
            "image_sha256": digest,
            "page_image_sha256": {"case_CW0.jpg": digest},
        }
        (self.dataset / "case_CW0.label.json").write_text(
            json.dumps(label, ensure_ascii=False), encoding="utf-8")
        manifest = {
            "schema_version": "1.0",
            "dataset_version": "test-version",
            "engine_version": "zhixia/test",
            "source": "zhixia:opencode:model",
            "generated_at": "2026-11-26T00:00:00+00:00",
            "image_count": 1,
            "approved_count": 1,
            "labels": [{
                "label_file": "case_CW0.label.json",
                "image_name": "case_CW0.jpg",
                "page_images": ["case_CW0.jpg"],
                "page_image_sha256": {"case_CW0.jpg": digest},
                "label_text": label["label_text"],
                "review_status": "approved",
                "reviewer": "ai-agent",
                "review_time": "2026-11-26T00:00:00+00:00",
                "source": "zhixia:opencode:model",
            }],
        }
        (self.dataset / "dataset.manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        self.hypotheses = self.root / "hypotheses"
        self.hypotheses.mkdir()
        (self.hypotheses / "case_CW0.localAi--ppocr-v4.txt").write_text(
            "姓名：XX\n检查所见：正常", encoding="utf-8")
        self.score_dir = self.root / "scores"
        self.score_dir.mkdir()

    def run_scorer(self, *extra):
        out = self.score_dir / "localAi--ppocr-v4.json"
        argv = [
            "--input", str(self.dataset),
            "--label-dir", str(self.dataset),
            "--hypothesis-dir", str(self.hypotheses),
            "--hypothesis-suffix", ".localAi--ppocr-v4.txt",
            "--require-approved", "--json-out", str(out),
        ]
        argv.extend(extra)
        return score.main(argv), out

    def test_scores_approved_label_into_raw_and_normalized(self):
        code, out = self.run_scorer()
        self.assertEqual(code, 0)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["dataset_version"], "test-version")
        self.assertEqual(report["labels_scored"], 1)
        self.assertEqual(report["summary"]["raw"]["cer"], 0.0)
        self.assertEqual(report["summary"]["normalized"]["cer"], 0.0)

    def test_missing_hypothesis_is_not_scored(self):
        (self.hypotheses / "case_CW0.localAi--ppocr-v4.txt").unlink()
        code, out = self.run_scorer()
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())

    def test_unapproved_label_fails_with_require_approved(self):
        path = self.dataset / "case_CW0.label.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["review_status"] = "pending"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out = self.run_scorer()
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
