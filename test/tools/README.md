# Tools suite

Shared harnesses and helpers for the other peer suites. Native homes stay in
`test/runners/` and `test/core/`:

- `test/runners/dataset_intake.py` — approved dataset intake.
- `test/runners/selection_loop.py` — descriptor selection.
- `test/runners/device_harness.py` — device row support.
- `test/core/compare_text.py` — OCR accuracy comparison.

## Runner entry

Tools are imported by the suites above, not run as an independent test layer;
their regression coverage is in `test/scripts/test_dataset_intake.py`,
`test/scripts/test_selection_loop.py`, `test/scripts/test_device_harness.py` and
`test/scripts/test_runtime_version.py` (all under `python3 scripts/build.py test`).
