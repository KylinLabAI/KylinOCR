# KylinOCR test suite map

All test automation lives under a top-level `test/` tree of **peer suites**.
Each suite owns one runner entry and points at its native case home; cases are
not duplicated into the peer directories.

| Suite | Native case home | Runner entry |
|---|---|---|
| `test/unit/` | `test/scripts/test_*.py` (build-script gates), `test/core/run_test.py` | `python3 scripts/build.py test`; `python3 test/core/run_test.py regression` |
| `test/integration/` | `test/runners/conformance.py`, `test/scripts/test_binding_coverage.py`, `test/scripts/test_abi_contract.py` | `python3 test/runners/conformance.py` |
| `test/e2e/` | `test/e2e/cases.py`, `test/e2e/fixtures.py`, `test/e2e/golden.json` | `python3 scripts/build.py test --e2e-langs cpp` (delegates to `test/e2e/run_e2e.py`) |
| `test/performance/` | `test/runners/release_performance.py`, `test/runners/benchmark_report.py`, `test/core/case_lists/benchmark.txt` | manual report command below; not a CI gate |
| `test/fixtures/` | `test/fixtures/`, `test/core/testfiles/performance/`, `test/core/testfiles/e2e/`, `test/e2e/golden.json`, `test/runners/golden.json` | consumed by the suites above |
| `test/tools/` | `test/runners/dataset_intake.py`, `test/runners/selection_loop.py`, `test/runners/device_harness.py`, `test/core/compare_text.py` | imported by the suites above |

The existing native homes (`test/core/`, `test/scripts/`, `test/runners/`,
`test/e2e/`, `test/case_lists/`) remain the implementation locations. The peer
directories (`unit/`, `integration/`, `performance/`, `fixtures/`, `tools/`) are
discovery maps with their own short READMEs — no case was moved and no runner
discovery path changed.

## Performance decision

`test/performance/` is declared as the **manual release performance** contract.
Its evidence is the human-triggered report described below, not an automatic
threshold gate. No suite claims coverage it cannot provide: the report is a
decision aid, and its `regressed` / `improved` / `stable` / `not comparable`
rows are performance observations, not correctness verdicts.

## Manual release performance report (TODO-022)

`runners/release_performance.py` writes one **human-triggered** performance
report per release. It is intentionally not registered in CI, a merge gate or an
automatic release script: a report is a decision aid, not a correctness proof, a
CI gate or a runtime engine selector for apps.

### Command

```bash
python3 test/runners/release_performance.py \
  --release v0.1.0 \
  --dataset-manifest "$TMPDIR/KylinOCR/dataset/dataset.manifest.json" \
  --output "$TMPDIR/KylinOCR/releases/v0.1.0" \
  --prior-report "$TMPDIR/KylinOCR/releases/v0.0.9/release-performance.json" \
  --confirm-manual
```

Add `--auto` to derive unset pins: `KYLIN_CORE_VERSION` from the repo `VERSION`,
`KYLIN_TOOLCHAIN` from the local compiler, `KYLIN_DEVICE` from the host platform
and `KYLIN_OCR_LIB_DIR` from `build/<platform>/release/stage/lib` or an installed
wrapper. Add `--auto-build` (requires `--auto`) to build the host core via
`scripts/build.py build --platform <host> --lang cpp --strict` when no facade
library is found; without it a missing library is a named error, never a silent
heavy build. Explicitly set environment values always win; every resolution is
recorded in `pin_sources` in the report so provenance stays auditable. The
dataset, output and prior-report arguments and `--confirm-manual` remain
mandatory.

There are no defaults for the dataset, output directory or prior report. All
four arguments and `--confirm-manual` are mandatory; omitting any of them, a
required pin or the confirmation stops the run with a named error **before any
engine is created**. Cloud rows need the separate `--allow-cloud` opt-in, device
rows need `--allow-devices`; neither happens without its flag.

### Prerequisites and pins

- Python 3. PNG/PPM/RGB fixtures need only the standard library; `Pillow` is
  additionally required for `.jpg` / `.jpeg` fixtures in an approved export.
- A core build exporting `libkylin_ocr_facade.*`, reachable through
  `KYLIN_OCR_LIB_DIR`. The facade catalog is the only engine source.
- An approved dataset export accepted by `dataset_intake.py`: schema `1.0`,
  `review_status: approved`, reviewer and ISO-8601 `review_time`. Its version,
  image hashes, fixture hash and approval state become report pins.
- Required environment pins: `KYLIN_CORE_VERSION`, `KYLIN_TOOLCHAIN`.
  Optional: `KYLIN_DEVICE` (default `host/<os>/<arch>`),
  `KYLIN_RELEASE_MANIFEST` (JSON map of staged asset names to byte sizes),
  `KYLIN_SCORE_DIR` (one score JSON per descriptor id, named
  `<type>--<implementation>.json`).
- SDK version comes from `VERSION`, git SHA from `git rev-parse HEAD`, model pin
  from the dataset manifest, vendor pins from descriptor capabilities.

### Measurement protocol

Every executable descriptor runs the same fixture set: one warm-up pass, then
five measured passes. Engine creation time is reported separately and is not
included in per-image latency. Each row carries per-image samples plus p50, p95,
throughput, peak resident memory, CPU time, raw CER/WER (`summary.raw` only) and
cloud token/cost metadata when supplied. Missing values are always
`n/a (<reason>)`; server-side resource usage is
`n/a (server side not measured)`. Cloud rows never contain keys, tokens,
secrets, credential values or raw image paths.

### Output and trend rules

`--output` receives `release-performance.json` (`schema_version` `1.0`) and
`release-performance.md`. Comparison with `--prior-report` is keyed by
descriptor id and fixture hash. A missing or invalid prior report produces a
baseline with every trend `not comparable`. Thresholds: p95 worse by >10% or
CER worse by >0.01 absolute is `regressed`; p95 better by ≥10% or CER better by
≥0.01 absolute with no threshold regression is `improved`; otherwise `stable`;
different pins or fixture hash is `not comparable`. The recommendation names
the descriptor ids needing further performance work. Link the Markdown report
from the release notes manually; no CI automation performs the link.

Skipped, `n/a (...)`, `not comparable`, failed and `regressed` rows are distinct
states: none of them implies a correctness verdict.
