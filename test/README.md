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
discovery maps with their own short READMEs.

The hermetic dependency-bootstrap gate is
`test/unit/test_non_interactive_git_env.py` (environment construction, output
redaction, lock-verified readiness, force/skip decisions, real build/pull call
sites, CI wiring and the operator contract). It is wired into the single
`python3 scripts/build.py test` entry and fails loud when the committed case file
is missing, so a renamed or deleted gate can never quietly disappear from CI.

OCR fixtures are split by purpose:
`test/core/testfiles/performance/` is the `ocr_label` approved dataset, while
`test/core/testfiles/e2e/` holds every other OCR fixture.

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

On Windows the `--auto` toolchain probe uses `CC` first, then `cl`, then
`clang` and `gcc`; an MSVC banner is validated from stdout **and** stderr
because `cl.exe` writes it to stderr. The self-tests inject a compiler probe
stub, so the strict gate does not need an externally configured `CC`.

There are no defaults for the dataset, output directory or prior report. All
four arguments and `--confirm-manual` are mandatory; omitting any of them, a
required pin or the confirmation stops the run with a named error **before any
engine is created**. Cloud rows need the separate `--allow-cloud` opt-in, device
rows need `--allow-devices`; neither happens without its flag.

### Prerequisites and pins

- Python 3. PNG/PPM/RGB fixtures need only the standard library; `Pillow` is
  additionally required for `.jpg` / `.jpeg` fixtures in an approved export.
- A core build exporting `libkylin_ocr_facade.*` in the app-owned stage or
  installed package. `--auto` records the resolved directory as the
  `KYLIN_OCR_LIB_DIR` reporting pin; runtime and E2E never require that env var.
  The facade catalog is the only engine source.
- On Windows, `release_performance.py` and `generate_hypotheses.py` preload the
  pinned ORT DLL from the app-owned bundle used by the facade: the staged
  `build/<platform>/<config>/stage/lib`, otherwise an installed wrapper's `lib`
  directory. Each runner registers that directory with `os.add_dll_directory`
  and loads the DLL by absolute path before the facade is imported. A missing
  DLL is a named error before engine creation; no module-location variable or
  host dev-tools default is consulted, and there is no fallback to a
  system-installed library.
- An LLM-labeled dataset export accepted by `dataset_intake.py`: schema `1.0`,
  `review_status: approved`. The label is generated by the high-quality offline
  labeling tool; there is no human review gate. The runner accepts an explicit
  folder inside or outside this repo; location is not a validity signal. Its
  dataset version, image hashes, fixture hash and approval state become pins.
- Required environment pins: `KYLIN_CORE_VERSION`, `KYLIN_TOOLCHAIN`.
  Optional: `KYLIN_DEVICE` (default `host/<os>/<arch>`),
  `KYLIN_RELEASE_MANIFEST` (JSON map of staged asset names to byte sizes; for
  the v6 tiers use `{"localAi/ppocr-v6-tiny":{"bytes":6270385},
  "localAi/ppocr-v6-small":{"bytes":31133545},
  "localAi/ppocr-v6-medium":{"bytes":138662763}}`),
  `KYLIN_SCORE_DIR` (one score JSON per descriptor id, named
  `<type>--<implementation>.json`). Scores are produced by KylinOCR's own
  `test/runners/score_ocr.py`; no external labeling tool is a runtime dependency.
- The stable performance dataset is committed at
  `test/core/testfiles/performance/`. Official reviewed reports are archived
  under `../kylin_app/apps/KylinOCR/reports/performance/`; raw run output may be
  generated anywhere the caller explicitly selects.
- SDK version comes from `VERSION`, git SHA from `git rev-parse HEAD`, model pin
  from the dataset manifest, vendor pins from descriptor capabilities.

### Scoring

Generate one raw CER/WER report per descriptor with:

```bash
python3 test/runners/score_ocr.py \
  --input test/core/testfiles/performance \
  --label-dir test/core/testfiles/performance \
  --hypothesis-dir <hypothesis-dir> \
  --hypothesis-suffix .<descriptor>.txt \
  --require-approved \
  --json-out <score-dir>/<type>--<implementation>.json
```

`score_ocr.py` reads the committed `.label.json` sidecars and `dataset.manifest.json`
directly, uses only `label_text` from `approved` labels, and reports `summary.raw`
plus a diagnostic `summary.normalized`. It is stdlib-only and independent of the
labeling tool.

### Measurement protocol

Every executable descriptor runs the same fixture set: one warm-up pass, then
five measured passes. Engine creation time is reported separately and is not
included in per-image latency. Each row carries per-image samples plus p50, p95,
throughput, peak resident memory, CPU time, raw CER/WER (`summary.raw` only) and
cloud token/cost metadata when supplied. Missing values are always
`n/a (<reason>)`; server-side resource usage is
`n/a (server side not measured)`. Cloud rows never contain keys, tokens,
secrets, credential values or raw image paths. On POSIX, peak RSS is
`getrusage(...).ru_maxrss` (KiB on Linux, bytes on macOS); on Windows it is
`GetProcessMemoryInfo(...).PeakWorkingSetSize`, a process-lifetime peak that is
not byte-for-byte comparable with POSIX `ru_maxrss`. When the Windows API
cannot be called the row carries `n/a (<reason>)`, never zero.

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

Prior-report rule (locked for every host): the first host run passes a
nonexistent `--prior-report` path and is a baseline; a second host passes the
first host's archived `release-performance.json` as a technical prior so pin
differences are visible, and its trends stay `not comparable` because platform,
device and toolchain differ. The same rule is recorded in the topic handoff and
the TODO-023 handoff.

## Evidence chain for system and device cells

`release_performance.py` stays facade-only: no test-only command bridge is
registered as a facade provider. Host system OCR evidence comes from
`conformance.py` with `KYLIN_SYSTEM_OCR_CMD` returning
`{"blocks":[{"text":...}]}` (a measured macOS `system/apple-vision` or Windows
`system/windows-auto` cell with latency and text, or a reason-bearing SKIP that
names the missing bridge). The command takes one image path as its final
argument. OHOS evidence comes from `device_harness.py --transport ohos`
(`system/ohos-core-vision`, or a SKIP that names the missing device/hap). Feed
these reports into `benchmark_report.py`
together with the approved scores; the resulting `benchmark-report.json`
contains `host` and `on-device` lanes and is consumed by `selection_loop.py`.
`benchmark_report.py` derives required comparison rows from the facade catalog
(`facade.catalog()` by default, or `--catalog <json>` for an offline catalog
snapshot); a measured descriptor absent from that catalog fails the report.
No absent bridge or device is ever turned into a pass.

### OHOS evidence capture

`device_harness.py --transport ohos --cases benchmark --fixtures
test/core/testfiles/performance --output-dir <temp>` writes `ohos.json` and
`device_harness.json` into the caller-selected directory. The driver HAP and an
online `hdc` target are external inputs; neither is committed here. Without
either input the run is `SKIP-with-reason` and the descriptor id is
`system/ohos-core-vision`. Such an artifact documents why the report cell stays
a placeholder; it is never converted into a measured PASS or a merged
`hosts.ohos-arm64` record.

### macOS host, iOS, and Android system evidence capture

On macOS, run `conformance.py --cases benchmark` without a bridge only to record
the explicit SKIP naming `KYLIN_SYSTEM_OCR_CMD`. With a bridge configured, its
JSON must contain at least one `blocks[].text`; the runner records latency,
text, descriptor `system/apple-vision`, fixture hash, and the approved dataset
version in every cell.

For mobile system rounds, pass `--descriptor-id system/apple-vision` with
`--transport ios-sim` or `ios-device`, and `--descriptor-id system/android-auto`
with `--transport android`. The `--descriptor-id` flag cannot override the
fixed OHOS descriptor. Each PASS case must contain `case`, `status`, `blocks`
(positive integer, not boolean), `text`, finite positive `latency_ms`, the
selected `descriptor_id`, the approved `dataset_version`, and `fixture_sha256`
matching the harness fixture hash. Artifacts are strict JSON. Without the
external APK/app/device the run emits a SKIP naming the missing input; no SKIP
is converted into a measured row.

A transport-level FAIL erases per-case rows in the store report, but a
case-level FAIL (the strict run gate trips while individual cases still carry
valid measurements) keeps those rows visible via `case_failures`; the lane
still reports FAIL through its fail count. Skipped, `n/a (...)`,
`not comparable`, failed and `regressed` rows are distinct states: none of them
implies a correctness verdict.

### Store review bundle generator (TODO-033)

`generate_review_bundle.py --evidence-dir <dir> --output-dir <dir>` turns a
caller-collected evidence directory into the reviewed store bundle
(`benchmark-report.json`, `benchmark-report.md`, `review-summary.md`) in one
command. Evidence contract: `conformance.json` and/or `device_harness.json`
(at least one), one or more `score--<KEY>.json` files (`<KEY>` is the report
key passed verbatim, e.g. `device:ios-sim` or `system:apple-vision`), and an
optional `pins.json` flat map of `group.name` pins. Validation is fail-closed
before any output is written: missing/unreadable evidence, wrong shapes, mixed
dataset versions, credential-looking values, measured descriptors absent from
the catalog, and a run with no measured rows at all stop the run. Output goes only to
the caller-selected directory; human work becomes report review (TODO-034).

### iOS and Android localAi evidence capture

`device_harness.py --transport android --android-apk <driver.apk>` and
`--transport ios-device --ios-app <Driver.app> --ios-device-udid <udid>` drive the
`localAi/ppocr-v6-tiny` descriptor. The driver app is an external input and is
never committed. Android must install a test APK exposing
`tech.kylinlab.kylin.ocr.test/androidx.test.runner.AndroidJUnitRunner`, read
fixtures from `/data/local/tmp/kylin_ocr_harness/`, and write
`results.json` there. Physical iOS must install a development-signed
driver bundle with bundle id `tech.kylinlab.kylin.ocr.test`; the host stages the
fixtures into the `.app` before install and reads JSON from the launch console.
`--transport ios-sim` uses the same app/bundle-id contract with
`--ios-sim-udid`.

Every PASS case must contain `case`, `status`, `blocks` (positive integer, not a
boolean), `text`, `latency_ms` (finite positive number), `descriptor_id`
(`localAi/ppocr-v6-tiny`), `dataset_version`, and `fixture_sha256` matching the
harness fixture hash. The version must match `dataset.manifest.json` beside the
fixtures; a missing, mismatched, non-finite or malformed field is a `FAIL`, never
a measured row. Artifacts are strict JSON: `NaN` and `Infinity` are rejected at
parse time and never written. Feed the emitted `device_harness.json` plus the corresponding
`score_ocr.py` JSON (`summary.raw` only) into `benchmark_report.py`; the report
carries per-case text, fixture hash and dataset version, derives throughput from
PASS latency samples, and rejects a score attached to a SKIP-only lane. SKIP
cases remain reason-bearing placeholders. Without an APK/app or an online device
the run emits a SKIP artifact naming the missing input, never a PASS.
