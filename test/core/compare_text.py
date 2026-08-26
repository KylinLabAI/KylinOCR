#!/usr/bin/env python3
"""compare_text.py — measure OCR accuracy against labeled ground truth.

Computes two accuracy metrics between OCR output and labeled text:

1. **Sequential accuracy** (Character Error Rate based) — Levenshtein edit
   distance. Sensitive to block ordering.

2. **Character-set recall** (order-independent) — what fraction of expected
   characters appear in the OCR output, regardless of order. Robust to
   engine block-ordering quirks.

Outputs JSON with both metrics. Pass/fail is based on the **better** of the
two (OCR block ordering is not part of recognition accuracy).

    {
      "expected_chars": 412,
      "actual_chars": 398,
      "edit_distance": 24,
      "sequential_accuracy": 0.9417,
      "char_set_recall": 0.9562,
      "accuracy": 0.9562,           // max(sequential, recall) — pass/fail metric
      "missing_chars": 18,
      "extra_chars": 6,
      "pass": true,
      "threshold": 0.85
    }

Normalization (applied to both texts before comparison):
  - NFKC Unicode normalization (full-width → half-width)
  - strip all whitespace (spaces, tabs, newlines)
  - remove common OCR-confusable punctuation: ，。：；、（）()
  - preserve medical symbols: ± ↑ ↓ % / etc.

Usage:
    python3 compare_text.py <expected.txt> <actual.txt> [--threshold 0.85]
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter


def normalize(text: str) -> str:
    """Normalize text for fair character-level comparison."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", "", text)
    punctuation = "，。：；、（）()·•▪.\"'`'\"""''…—-"
    text = text.translate(str.maketrans("", "", punctuation))
    return text


def levenshtein(expected: str, actual: str) -> tuple[int, int, int]:
    """Compute Levenshtein distance between expected and actual text.

    Returns (distance, missing_chars, extra_chars) where:
      - missing_chars: expected chars not recognized (deletions)
      - extra_chars: actual chars not in expected (insertions)
    """
    n, m = len(expected), len(actual)
    if n == 0:
        return m, 0, m
    if m == 0:
        return n, n, 0

    dp = [[(0, 0, 0)] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = (i, 0, i)
    for j in range(1, m + 1):
        dp[0][j] = (j, j, 0)

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if expected[i - 1] == actual[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                sub = (dp[i - 1][j - 1][0] + 1,
                       dp[i - 1][j - 1][1], dp[i - 1][j - 1][2])
                ins = (dp[i][j - 1][0] + 1,
                       dp[i][j - 1][1] + 1, dp[i][j - 1][2])
                dele = (dp[i - 1][j][0] + 1,
                        dp[i - 1][j][1], dp[i - 1][j][2] + 1)
                dp[i][j] = min(sub, ins, dele, key=lambda x: x[0])

    dist, extra, missing = dp[n][m]
    return dist, missing, extra


def char_set_recall(expected: str, actual: str) -> float:
    """Order-independent recall: fraction of expected chars present in actual.

    Uses multiset (Counter) comparison. Returns 0.0–1.0.
    Robust to engine block-ordering quirks.
    """
    exp_counts = Counter(expected)
    act_counts = Counter(actual)
    matched = sum((exp_counts & act_counts).values())
    total_expected = sum(exp_counts.values())
    return matched / total_expected if total_expected > 0 else 1.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure OCR accuracy vs labeled text.")
    parser.add_argument("expected", help="Path to labeled ground-truth .txt file")
    parser.add_argument("actual", help="Path to OCR output .txt file")
    parser.add_argument("--threshold", type=float, default=0.85,
                        help="Pass threshold (default: 0.85)")
    args = parser.parse_args()

    with open(args.expected, "r", encoding="utf-8") as f:
        expected_raw = f.read()
    with open(args.actual, "r", encoding="utf-8") as f:
        actual_raw = f.read()

    expected = normalize(expected_raw)
    actual = normalize(actual_raw)

    distance, missing, extra = levenshtein(expected, actual)
    max_len = max(len(expected), len(actual))
    sequential_accuracy = 1.0 - (distance / max_len) if max_len > 0 else 1.0
    recall = char_set_recall(expected, actual)
    accuracy = max(sequential_accuracy, recall)

    result = {
        "expected_chars": len(expected),
        "actual_chars": len(actual),
        "edit_distance": distance,
        "sequential_accuracy": round(sequential_accuracy, 4),
        "char_set_recall": round(recall, 4),
        "accuracy": round(accuracy, 4),
        "missing_chars": missing,
        "extra_chars": extra,
        "pass": accuracy >= args.threshold,
        "threshold": args.threshold,
    }

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
