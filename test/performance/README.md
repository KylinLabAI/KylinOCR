# Performance suite

This peer suite declares the performance contract for KylinOCR without inventing
a CI correctness gate. The executable evidence lives in `test/runners/`:

- `test/runners/release_performance.py` — human-triggered release report.
- `test/runners/benchmark_report.py` — benchmark aggregation.
- `test/core/testfiles/performance/` — stable image + same-stem `.txt` fixtures.
- `test/core/case_lists/benchmark.txt` — `ALL` discovers every supported image in that folder.
- `python3 test/core/run_test.py --list` — lists every discovered fixture and label.

## Runner entry and contract

- `python3 test/runners/release_performance.py --release <v> --dataset-manifest <path> --output <dir> --prior-report <path> --confirm-manual`
- The report is a manual decision aid: no CI gate, merge gate, runtime selector
  or automatic threshold enforcement is claimed. Thresholds are reported as
  `regressed` / `improved` / `stable` / `not comparable`; the recommendation
  names descriptor ids needing work.

See `../README.md` for the full measurement protocol and output rules.
