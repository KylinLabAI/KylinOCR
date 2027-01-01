#!/usr/bin/env python3
"""C4 lane / CI-hygiene / cleanup regression guard (plan 04, AC-9).

Asserts the structural promises the CI lane makes, over the actual files:

  * no vendor secret, live-cloud config, or device command in any CI workflow;
  * the decision case list is deterministic (`ALL`) and `regression` is not a
    decision input (`RANDOM`);
  * runtime outputs may use any explicit path, inside or outside the repo;
  * the report trigger defaults to `local-manual` (CI never produces accuracy).

    python3 test/scripts/test_ci_lanes.py
"""

import importlib.util
import re
import sys
import tempfile
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
RUNNERS = SDK_ROOT / "test" / "runners"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, RUNNERS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


conf = _load("conformance")
benchmark_report = _load("benchmark_report")


def _load_build():
    """Import `scripts/build.py` so lane contracts read the SAME slot constants.

    Duplicating `EXPECTED_RELEASE_SLOTS` in a test would let the release contract
    drift from the gate it is asserting: the test would stay green while the real
    completeness assertion required a different set.
    """
    spec = importlib.util.spec_from_file_location("kylinocr_lane_build",
                                                 SDK_ROOT / "scripts" / "build.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build = _load_build()

FORBIDDEN = (
    "DEEPSEEK_API_KEY",
    "GLM_API_KEY",
    "KYLIN_CLOUD_TOKEN",
    "KYLIN_CLOUD_ENDPOINT",
    "KYLIN_SYSTEM_OCR_CMD",
    "device_harness",
    "release_performance.py",
    "xcrun devicectl",
    "xcrun simctl",
    "adb ",
    "hdc ",
)

WORKFLOW_GLOBS = (".github/workflows/*.yml", ".github/workflows/*.yaml",
                  ".github/actions/**/*.yml", ".github/actions/**/*.yaml",
                  ".woodpecker/*.yml", ".woodpecker/*.yaml", ".woodpecker/*",
                  ".woodpecker/**/*.yml", ".woodpecker/**/*.yaml")


def workflow_files():
    files = []
    for pattern in WORKFLOW_GLOBS:
        files.extend(sorted(SDK_ROOT.glob(pattern)))
    return [path for path in files if path.is_file()]


class CiHygieneTests(unittest.TestCase):
    def test_workflow_files_exist(self):
        self.assertTrue(workflow_files(), "expected at least one CI workflow file")

    def test_no_vendor_secret_or_live_call_in_ci(self):
        offenders = []
        for path in workflow_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            for token in FORBIDDEN:
                if token in text:
                    offenders.append(f"{path.relative_to(SDK_ROOT)}: {token}")
        self.assertEqual(offenders, [],
                         "CI must never carry vendor secrets, live-cloud config, "
                         "or device commands")

    def test_ci_never_runs_the_decision_benchmark(self):
        offenders = []
        for path in workflow_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            if "--cases benchmark" in text or "run_benchmark" in text:
                offenders.append(str(path.relative_to(SDK_ROOT)))
        self.assertEqual(offenders, [])

    def test_ci_never_invokes_the_manual_release_performance_runner(self):
        offenders = []
        for path in workflow_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            if "release_performance.py" in text:
                offenders.append(str(path.relative_to(SDK_ROOT)))
        self.assertEqual(offenders, [],
                         "the release performance report is human-triggered only")


class CaseListTests(unittest.TestCase):
    def _read(self, name):
        return (SDK_ROOT / "test" / "core" / "case_lists" / name).read_text(
            encoding="utf-8")

    def test_benchmark_is_deterministic_all(self):
        self.assertRegex(self._read("benchmark.txt"), r"(?m)^ALL$")

    def test_regression_is_not_a_decision_input(self):
        self.assertRegex(self._read("regression.txt"), r"(?m)^RANDOM$")


    def test_report_trigger_defaults_to_local_manual(self):
        import json
        import io
        from contextlib import redirect_stderr, redirect_stdout
        with tempfile.TemporaryDirectory(prefix="kylin-lane-") as tmp:
            tmp = Path(tmp)
            conformance = tmp / "conformance.json"
            conformance.write_text(json.dumps({
                "run_id": "20261107T000000Z",
                "cases": "benchmark",
                "fixtures": [{"name": "alpha.png", "sha256": "a" * 64}],
                "cells": [{"channel": "system", "tier_or_vendor": "default",
                           "fixture": "alpha.png", "image_sha256": "a" * 64,
                           "status": "SKIP", "reason": "no bridge",
                           "latency_ms": 0, "orientation": "landscape",
                           "dataset_version": "ds-1", "gt_source": "ocr_label:approved"}],
                "dataset": {"dataset_version": "ds-1", "source": "ocr_label",
                            "engine_version": "rapidocr", "image_count": 1,
                            "approved_count": 1},
                "dataset_coverage": {"covered": 1, "selected": 1},
            }), encoding="utf-8")
            catalog = tmp / "catalog.json"
            catalog.write_text(json.dumps(benchmark_report.DEFAULT_CATALOG),
                               encoding="utf-8")
            out = tmp / "run"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = benchmark_report.main(["--conformance", str(conformance),
                                              "--catalog", str(catalog),
                                              "--output-dir", str(out)])
            self.assertEqual(code, 0)
            report_path = next(out.rglob("benchmark-report.json"))
            payload = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["trigger"], "local-manual")


class LaneContractTests(unittest.TestCase):
    def test_conformance_benchmark_requires_dataset(self):
        code = conf.main(["--cases", "benchmark"])
        self.assertEqual(code, 1)

    def test_dataset_intake_error_type_is_public(self):
        intake = _load("dataset_intake")
        self.assertTrue(issubclass(intake.DatasetError, RuntimeError))


def _github_jobs(text):
    """Split a GitHub workflow `jobs:` mapping into {job_id: block_text}.

    Line-based on purpose: these suites are stdlib-only, and PyYAML is not a
    dependency contributors are expected to have. Job ids are the only 2-space
    keys under a 0-space `jobs:`, so that indent is enough to identify them.
    Trailing comments and quoted ids are tolerated so a cosmetic workflow edit
    cannot fail the contract spuriously.
    """
    jobs = {}
    in_jobs = False
    current = None
    block = []
    for line in text.splitlines():
        if re.match(r"^jobs:\s*(?:#.*)?$", line):
            in_jobs = True
            continue
        if not in_jobs:
            continue
        if line and not line.startswith(" "):
            break                       # a later top-level key ends the mapping
        match = re.match(r"""^  (?:"([A-Za-z0-9_.-]+)"|([A-Za-z0-9_.-]+)):\s*(?:#.*)?$""",
                         line)
        if match:
            if current:
                jobs[current] = "\n".join(block)
            current = match.group(1) or match.group(2)
            block = [line]
        elif current:
            block.append(line)
    if current:
        jobs[current] = "\n".join(block)
    return jobs


def _e2e_matrix_rows(block):
    """Map `platform` -> whether that `include:` row carries `e2e: true`."""
    rows = {}
    current = None
    for line in block.splitlines():
        match = re.match(r"\s+-\s+platform:\s*(\S+)(?:\s+#.*)?\s*$", line)
        if match:
            current = match.group(1)
            rows[current] = False
        elif current and re.match(r"\s+e2e:\s*true(?:\s+#.*)?\s*$", line):
            rows[current] = True
    return rows


def _matrix_rows(block):
    """Map `platform` -> {key: value} for each `include:` row of a matrix."""
    rows = {}
    current = None
    for line in block.splitlines():
        if re.match(r"\s+steps:\s*(?:#.*)?$", line):
            break                       # the matrix is over; steps follow
        match = re.match(r"\s+-\s+platform:\s*(\S+)(?:\s+#.*)?\s*$", line)
        if match:
            current = match.group(1)
            rows[current] = {}
            continue
        pair = (re.match(r"\s+([A-Za-z0-9_-]+):\s*(\S*)(?:\s+#.*)?\s*$", line)
                if current else None)
        if pair:
            rows[current][pair.group(1)] = pair.group(2)
    return rows


# A lane reaches build.py through one of four spellings; `test` is the subcommand
# that runs a sample. `%SCRIPT%` is the Windows cmd spelling (OHOS row).
_TEST_COMMAND = re.compile(
    r"(?:scripts[\\/]build\.py|%SCRIPT%|\$\{?SCRIPT\}?)\"?\s+test\b")


def _test_segments(command):
    """Every `… test …` segment of a command, one per `&&` chunk.

    A lane may chain several build.py calls on one physical line; each `test` call
    decides which cell runs, so flags from a neighbouring call must not contaminate
    the verdict — and stopping at the first `&&` would skip a second `test` call
    that really runs a cell.
    """
    segments = []
    for chunk in command.split("&&"):
        match = _TEST_COMMAND.search(chunk)
        if match:
            segments.append(chunk[match.start():])
    return segments


def _lane_files():
    """Every lane file, discovered rather than listed: a NEW lane is covered."""
    lanes = []
    for base, pattern in ((SDK_ROOT / ".github" / "workflows", "*.y*ml"),
                          (SDK_ROOT / ".woodpecker", "**/*.y*ml")):
        if base.is_dir():
            lanes.extend(sorted(base.glob(pattern)))
    return lanes


def _fold_commands(text):
    """Fold `\\`-continued lines into one logical command; drop comments.

    The GitHub E2E gate spans three physical lines, so a per-line scan would miss
    `--lang` / `--e2e-langs` written on a continuation line — exactly where a
    language registration hides.
    """
    folded = []
    pending = ""
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        stripped = line.rstrip()
        continued = stripped.endswith("\\")
        pending += " " + (stripped[:-1] if continued else stripped)
        if not continued:
            folded.append(pending.strip())
            pending = ""
    if pending.strip():
        folded.append(pending.strip())
    return "\n".join(folded)


def _flag_values(command, name):
    """Every value of `--name value` / `--name=value`, comma-split; [] if absent.

    Both spellings run the same argparse option, so a scan that only knows the
    whitespace form would let `--e2e-langs=...,rust` register silently. A quoted
    value is captured whole: `build.py` strips whitespace per token, so
    `"cpp, rust"` selects `rust` even though the list has a space. All occurrences
    are collected: a lane can chain `build … && test … && package …` on one line,
    and only the `test` occurrence decides what runs.
    """
    values = []
    for match in re.finditer(r"""%s(?:=|\s+)("[^"]*"|'[^']*'|\S+)""" % name, command):
        values.extend(token.strip().strip("'\"")
                      for token in match.group(1).split(","))
    return values


class ReleaseGateTests(unittest.TestCase):
    """Plan §7 P5.3 — a publishing release path must run the E2E gate.

    A green release is not "it compiled": it is "the artifact ran" (R-12). These
    checks fail if a publishing path can reach its publish step without a
    `scripts/build.py test --strict` gate, so the gate cannot be removed silently.
    """

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def test_github_release_publishes_only_behind_the_e2e_gate(self):
        jobs = _github_jobs(self._read(".github/workflows/release.yml"))
        self.assertIn("publish-release", jobs)
        # The publisher must wait on the native builder that runs the gate.
        self.assertRegex(jobs["publish-release"],
                         r"needs:\s*\[[^\]]*build-native")
        native = jobs.get("build-native", "")
        # Comments are stripped first: a comment mentioning `test --strict` is
        # documentation, not a gate.
        commands = "\n".join(line for line in native.splitlines()
                             if not line.lstrip().startswith("#"))
        self.assertRegex(commands, r"(?m)^\s+python3\s+scripts/build\.py\s+test\b")
        self.assertIn("--strict", commands)
        # Only the rows that can execute their own artifact may claim a pass:
        # `run_e2e()` is desktop-only, so flagging a mobile row would be a
        # simulated green.
        self.assertEqual({platform for platform, on in _e2e_matrix_rows(native).items() if on},
                         {"darwin-arm64", "darwin-x64", "linux-x64", "windows-x64"})
        self.assertRegex(native, r"if:\s*\$\{\{\s*matrix\.e2e\s*==\s*true\s*\}\}")

    def test_woodpecker_release_builders_run_e2e_and_block_publish(self):
        root = SDK_ROOT / ".woodpecker"
        hub = self._read(".woodpecker/release-hub.yaml")
        builders = []
        for path in sorted(root.glob("release-*.yaml")):
            if path.name == "release-hub.yaml":
                continue
            text = path.read_text(encoding="utf-8")
            if "package" not in text or not ("build.py build" in text
                                              or '"$SCRIPT" build' in text):
                continue
            # Commands only — a comment saying "test --strict runs after the
            # build" is documentation, not a gate.
            commands = "\n".join(line for line in text.splitlines()
                                 if not line.lstrip().startswith("#"))
            self.assertRegex(
                commands,
                r"""(?m)^\s+-\s+python3?\s+(?:scripts/build\.py|"\$SCRIPT")\s+test\b.*--strict""",
                "%s must run the E2E gate" % path.name)
            builders.append(path.stem)
        self.assertTrue(builders, "expected at least one release builder")
        hub_commands = "\n".join(line for line in hub.splitlines()
                                if not line.lstrip().startswith("#"))
        for name in builders:
            self.assertRegex(hub_commands,
                             r"(?m)^\s*depends_on:\s*\[[^\]]*%s" % re.escape(name),
                             "the hub must wait on %s" % name)
        self.assertRegex(hub_commands, r"(build\.py|\"\$SCRIPT\")\s+publish")


class TierBRustDesktopCellTest(unittest.TestCase):
    """Plan §7 P5-E (R-16): `rust` is claimed exactly where a lane can build it.

    R-16 root cause (measured on windows-x64, 2026-11-08, `--threads 1`):
    the sample loaded a fresh `Library` for every case and dropped it at the end
    of that case, which unloaded ONNX Runtime; the next case's first engine
    creation then repaid ORT's ~20 s initialization. A single process-wide handle
    (C01 still performs its own `Library::load` to exercise the load path) drops
    the 13-case inventory from 471.3 s to 231.8 s, all 13 cases passing — the
    same order as `cpp` (385.4 s for 14 cases), not the ~200x the per-case-process
    measurement implied.

    `rust` needs cargo only (no cgo, no system C compiler), and the GitHub desktop
    images ship Rust stable, so it joins the cell on windows-x64, linux-x64 and
    darwin-arm64 — the rows plan §6.1 lists it for. darwin-x64's required set has
    no rust. No Woodpecker lane runs the rust E2E sample (the Windows agents carry
    cargo but do not claim the cell; the Intel macOS agent carries no cargo), so
    none of them may claim it.
    """

    RUST_ROWS = {"darwin-arm64", "linux-x64", "windows-x64"}

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def _sample_dir(self):
        match = re.search(r'"rust":\s*"([^"]+)"', self._read("scripts/build.py"))
        self.assertIsNotNone(match, "SAMPLE_DIRS must map rust to a sample")
        return match.group(1)

    def test_rust_sample_route_exists_on_every_desktop_os(self):
        sample = SDK_ROOT / "samples" / self._sample_dir()
        self.assertTrue((sample / "run.sh").is_file(), "%s/run.sh" % sample)
        self.assertTrue((sample / "run.cmd").is_file(), "%s/run.cmd" % sample)

    def test_the_sample_holds_one_library_for_the_process(self):
        """R-16 regression pin: no case may re-load (and therefore unload) the core.

        `Library::load` in `run()` is the process-wide handle and C01's own load is
        the load-path check; a third occurrence means a case is back to the per-case
        pattern that re-initialized ONNX Runtime every case.
        """
        source = (SDK_ROOT / "samples" / self._sample_dir() / "src" / "main.rs").read_text(
            encoding="utf-8")
        self.assertEqual(source.count("Library::load"), 2,
                         "expected one process-wide load plus C01's load-path check")
        self.assertIn("library: Library", source,
                      "Context must own the shared handle")

    def test_github_release_rows_claim_rust_where_cargo_exists(self):
        text = self._read(".github/workflows/release.yml")
        rows = _matrix_rows(_github_jobs(text)["build-native"])
        e2e_rows = {platform: row for platform, row in rows.items()
                    if row.get("e2e") == "true"}
        self.assertTrue(e2e_rows, "expected E2E rows in build-native")
        for platform, row in e2e_rows.items():
            self.assertIn("e2e-langs", row,
                          "%s: an E2E row must declare e2e-langs" % platform)
            languages = [token.strip() for token in row["e2e-langs"].split(",")]
            self.assertIn("cpp", languages, "%s: the cpp cell always runs" % platform)
            if platform in self.RUST_ROWS:
                self.assertIn("rust", languages,
                              "%s: rust is required on this row (plan §6.1)" % platform)
            else:
                self.assertNotIn("rust", languages,
                                 "%s: the required language set has no rust" % platform)
        self.assertIn("--e2e-langs ${{ matrix.e2e-langs }}", _fold_commands(text),
                      "the E2E gate must use the per-row language set")

    def test_woodpecker_lanes_do_not_claim_rust(self):
        sample = self._sample_dir()
        for path in _lane_files():
            if ".woodpecker" not in path.parts:
                continue
            rel = path.relative_to(SDK_ROOT)
            for command in _fold_commands(path.read_text(encoding="utf-8")).splitlines():
                self.assertNotIn(sample, command,
                                 "%s: no Woodpecker lane runs the rust E2E sample" % rel)
                if not _TEST_COMMAND.search(command):
                    continue
                for segment in _test_segments(command):
                    for flag in ("--e2e-langs", "--lang"):
                        self.assertNotIn("rust", _flag_values(segment, flag),
                                         "%s: no Woodpecker lane runs the rust E2E sample"
                                         % rel)


class TierBGoDesktopCellTest(unittest.TestCase):
    """Plan §7 P5-C, language `go`: claimed exactly where a lane can build it.

    `go` is a cgo binding, so the sample needs a Go toolchain AND a C compiler.
    The GitHub release rows run on hosted runners that carry both (Go 1.23 plus
    clang/gcc), so `go` joins the `cpp` cell on windows-x64, linux-x64 and
    darwin-x64 — and NOT on darwin-arm64, whose required language set in plan §6.1
    has no go. The Woodpecker agents cannot link it at all — the Windows agent has
    MSVC but no gcc/clang for cgo, and the Intel macOS agent carries no Go — so
    no Woodpecker lane may claim it; those rows stay `cpp`-only and the deferral is
    recorded in the plan.
    """

    GO_ROWS = {"darwin-x64", "linux-x64", "windows-x64"}

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def _sample_dir(self):
        match = re.search(r'"go":\s*"([^"]+)"', self._read("scripts/build.py"))
        self.assertIsNotNone(match, "SAMPLE_DIRS must map go to a sample")
        return match.group(1)

    def test_go_sample_route_exists_on_every_desktop_os(self):
        sample = SDK_ROOT / "samples" / self._sample_dir()
        self.assertTrue((sample / "run.sh").is_file(), "%s/run.sh" % sample)
        self.assertTrue((sample / "run.cmd").is_file(), "%s/run.cmd" % sample)

    def test_github_release_rows_claim_go_only_where_cgo_can_build(self):
        text = self._read(".github/workflows/release.yml")
        rows = _matrix_rows(_github_jobs(text)["build-native"])
        e2e_rows = {platform: row for platform, row in rows.items()
                    if row.get("e2e") == "true"}
        self.assertTrue(e2e_rows, "expected E2E rows in build-native")
        for platform, row in e2e_rows.items():
            # An E2E row must declare the set: the gate passes the matrix value
            # through with no fallback, so a missing key fails the lane at runtime.
            self.assertIn("e2e-langs", row,
                          "%s: an E2E row must declare e2e-langs" % platform)
            # Membership, not the whole string: another Tier B language may join
            # these rows later without failing the go contract.
            languages = [token.strip() for token in row["e2e-langs"].split(",")]
            self.assertIn("cpp", languages, "%s: the cpp cell always runs" % platform)
            if platform in self.GO_ROWS:
                self.assertIn("go", languages,
                              "%s: go is required on this row (plan §6.1)" % platform)
            else:
                self.assertNotIn("go", languages,
                                 "%s: the required language set has no go" % platform)
        # Declaring the set is not enough: the gate has to consume it, otherwise
        # the row silently falls back to the cpp-only default.
        self.assertIn("--e2e-langs ${{ matrix.e2e-langs }}", _fold_commands(text),
                      "the E2E gate must use the per-row language set")

    def test_woodpecker_agents_that_cannot_build_cgo_do_not_claim_go(self):
        sample = self._sample_dir()
        for path in _lane_files():
            if ".woodpecker" not in path.parts:
                continue
            rel = path.relative_to(SDK_ROOT)
            for command in _fold_commands(path.read_text(encoding="utf-8")).splitlines():
                # Running the sample outside `build.py test` is the same claim in
                # a different spelling.
                self.assertNotIn(sample, command,
                                 "%s: this agent cannot build cgo" % rel)
                if not _TEST_COMMAND.search(command):
                    continue
                for segment in _test_segments(command):
                    for flag in ("--e2e-langs", "--lang"):
                        self.assertNotIn("go", _flag_values(segment, flag),
                                         "%s: this agent cannot build cgo" % rel)


class TierBNodeDesktopCellTest(unittest.TestCase):
    """Plan §7 P5-C, language `node`: claimed where a lane can run koffi.

    `node` is a koffi FFI binding — no compiler and no cgo — so the sample needs
    only Node 22 plus an installed `koffi`. Every GitHub release runner carries
    Node 22, and plan §6.1 requires node on every desktop-native row (darwin-arm64
    included — unlike `go`, whose cgo toolchain is absent there), so node joins the
    cell on all four. The Woodpecker agents cannot run it: the Windows agent
    resolves DevEco's Node 18 while npm 11 refuses node < 20, and the Intel macOS
    agent carries no node/npm (the release-hub Linux agent compiles nothing), so no
    Woodpecker lane may claim it. Measured on windows-x64 2026-11-08: 15 pass /
    0 fail / 0 skip / 3 n/a in ~8 min 31 s for the `cpp,node` gate — genuinely
    green; its own per-case cost was not re-profiled in P5-E (R-16 was the rust
    sample's handle lifetime, not the binding boundary).
    """

    # The currently schedulable desktop rows; extend this when the planned
    # windows-arm64 / linux-arm64 rows enter the release matrix (plan §6.1).
    NODE_ROWS = {"darwin-arm64", "darwin-x64", "linux-x64", "windows-x64"}

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def _sample_dir(self):
        match = re.search(r'"node":\s*"([^"]+)"', self._read("scripts/build.py"))
        self.assertIsNotNone(match, "SAMPLE_DIRS must map node to a sample")
        return match.group(1)

    def test_node_sample_route_exists_on_every_desktop_os(self):
        sample = SDK_ROOT / "samples" / self._sample_dir()
        self.assertTrue((sample / "run.sh").is_file(), "%s/run.sh" % sample)
        self.assertTrue((sample / "run.cmd").is_file(), "%s/run.cmd" % sample)

    def test_github_release_rows_claim_node_on_every_desktop_runner(self):
        text = self._read(".github/workflows/release.yml")
        rows = _matrix_rows(_github_jobs(text)["build-native"])
        e2e_rows = {platform: row for platform, row in rows.items()
                    if row.get("e2e") == "true"}
        self.assertTrue(e2e_rows, "expected E2E rows in build-native")
        for platform, row in e2e_rows.items():
            self.assertIn("e2e-langs", row,
                          "%s: an E2E row must declare e2e-langs" % platform)
            # Membership, not the whole string: other Tier B languages join these
            # rows without failing the node contract.
            languages = [token.strip() for token in row["e2e-langs"].split(",")]
            self.assertIn("cpp", languages, "%s: the cpp cell always runs" % platform)
            if platform in self.NODE_ROWS:
                self.assertIn("node", languages,
                              "%s: node is required on this row (plan §6.1)" % platform)
            else:
                self.assertNotIn("node", languages,
                                 "%s: the required language set has no node" % platform)
        self.assertIn("--e2e-langs ${{ matrix.e2e-langs }}", _fold_commands(text),
                      "the E2E gate must use the per-row language set")

    def test_release_gate_provisions_koffi_before_claiming_node(self):
        native = _github_jobs(self._read(".github/workflows/release.yml"))["build-native"]
        commands = _fold_commands(native)
        # `--strict` turns "koffi is not installed" into a hard failure, so a row
        # that claims node must install it into the wrapper's own node_modules
        # first — and before the gate runs, or the install is useless.
        self.assertRegex(commands, r"""npm\s+(?:ci|install)\b[^\n]*koffi""",
                         "the node cell needs koffi installed")
        self.assertIn("wrappers/node", commands,
                      "koffi must be installed where the wrapper resolves it")
        self.assertLess(commands.index("koffi"), commands.index("build.py test"),
                        "koffi must be provisioned before the E2E gate runs")
        # Only node rows may pay for (and depend on) the npm step: an unconditional
        # install would make a cpp-only row fail on a host with no npm.
        self.assertIn("matrix.e2e == true", commands,
                      "the npm step must not run on non-E2E rows")
        self.assertIn("contains(matrix.e2e-langs, 'node')", commands,
                      "the npm step must be conditional on the row claiming node")

    def test_woodpecker_agents_without_a_usable_node_do_not_claim_node(self):
        sample = self._sample_dir()
        for path in _lane_files():
            if ".woodpecker" not in path.parts:
                continue
            rel = path.relative_to(SDK_ROOT)
            for command in _fold_commands(path.read_text(encoding="utf-8")).splitlines():
                # Running the sample outside `build.py test` is the same claim in
                # a different spelling.
                self.assertNotIn(sample, command,
                                 "%s: this agent has no usable node/koffi" % rel)
                if not _TEST_COMMAND.search(command):
                    continue
                for segment in _test_segments(command):
                    for flag in ("--e2e-langs", "--lang"):
                        self.assertNotIn("node", _flag_values(segment, flag),
                                         "%s: this agent has no usable node/koffi" % rel)


class TierBJsLiteWasmCellTest(unittest.TestCase):
    """Plan §7 P5-C, language `js-lite`: a BLOCKED cell with a registered row.

    `js-lite` wraps an Emscripten build of the same C ABI, and nothing in this repo
    produces that core: it links ONNX Runtime and KylinMask, neither of which has a
    wasm32 slice available here, and no Emscripten toolchain is provisioned (plan
    R-10). The binding, its packaging branch and its sample are authored and
    unit-verified (P4), so this is a BLOCKED CELL, not a broken binding — the
    structural tier runs, the case set cannot. No lane may claim it, and the
    registered `wasm32` row must stay unscheduled so it can never go green.

    Measured on windows-x64 2026-11-08 with KYLIN_WASM_CORE_DIR unset:
      `build --lang js-lite --platform any --strict` -> exit 1 ("no wasm32 core
      staged ... BLOCKED, not simulated"), nothing staged;
      `test --lang js-lite` (no --strict)            -> exit 0, structural tier
      (`node --check`) only;
      `test --lang js-lite --strict` and any
      `--e2e-langs js-lite --strict`                 -> exit 1 at the E2E gate;
      the sample against an empty --lib-dir          -> exit 2, blocker text,
      no report written.
    """

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def _sample_dir(self):
        match = re.search(r'"js-lite":\s*"([^"]+)"', self._read("scripts/build.py"))
        self.assertIsNotNone(match, "SAMPLE_DIRS must map js-lite to a sample")
        return match.group(1)

    def test_sample_route_and_structural_suite_exist(self):
        sample = SDK_ROOT / "samples" / self._sample_dir()
        self.assertTrue((sample / "run.sh").is_file(), "%s/run.sh" % sample)
        self.assertTrue((sample / "run.cmd").is_file(), "%s/run.cmd" % sample)
        self.assertTrue((sample / "main.js").is_file(), "%s/main.js" % sample)
        self.assertTrue(
            (SDK_ROOT / "test" / "scripts" / "test_js_lite_binding.py").is_file(),
            "the structural suite that pins the binding is missing")

    def test_no_lane_claims_the_blocked_js_lite_cell(self):
        sample = self._sample_dir()
        for path in _lane_files():
            rel = path.relative_to(SDK_ROOT)
            for command in _fold_commands(path.read_text(encoding="utf-8")).splitlines():
                # Direct invocation is the same claim as `--e2e-langs js-lite`.
                self.assertNotIn(sample, command,
                                 "%s: the wasm32 core is blocked (R-10)" % rel)
                if not _TEST_COMMAND.search(command):
                    continue
                for segment in _test_segments(command):
                    for flag in ("--e2e-langs", "--lang"):
                        languages = _flag_values(segment, flag)
                        self.assertNotIn("js-lite", languages,
                                         "%s: js-lite has no runnable core (R-10)" % rel)
                        self.assertNotIn("wasm", languages,
                                         "%s: js-lite has no runnable core (R-10)" % rel)

    def test_no_github_matrix_claims_wasm_or_js_lite(self):
        # Every GitHub job with a matrix, not just build-native: a separate
        # `build-wasm` job would pass `${{ matrix.e2e-langs }}` to the gate, so a
        # row declaring js-lite there would otherwise evade the per-row checks.
        seen = 0
        for path in _lane_files():
            if ".github" not in path.parts:
                continue
            rel = path.relative_to(SDK_ROOT)
            for job, block in _github_jobs(path.read_text(encoding="utf-8")).items():
                for platform, row in _matrix_rows(block).items():
                    seen += 1
                    self.assertNotIn("wasm", platform.lower(),
                                     "%s/%s: no wasm runner row exists" % (rel, job))
                    languages = [token.strip()
                                 for token in row.get("e2e-langs", "").split(",")]
                    self.assertNotIn("js-lite", languages,
                                     "%s/%s: the js-lite cell is blocked (R-10)"
                                     % (rel, job))
                    self.assertNotIn("wasm", languages,
                                     "%s/%s: the js-lite cell is blocked (R-10)"
                                     % (rel, job))
        self.assertGreater(seen, 0, "expected at least one parsed GitHub matrix row")

    def test_wasm_row_is_registered_but_never_scheduled(self):
        lane = SDK_ROOT / ".woodpecker" / "ci-wasm.yaml"
        self.assertTrue(lane.is_file(),
                        "the wasm32 row must stay registered as a recorded gap")
        text = lane.read_text(encoding="utf-8")
        # Disabled by construction: `evaluate: 'false'` creates no pipeline at all,
        # so the row cannot turn green before a real core exists. Single or double
        # quotes are both valid YAML.
        self.assertRegex(text, r"""(?m)^\s*evaluate:\s*['"]false['"]\s*$""")
        commands = _fold_commands(text).splitlines()
        builds = [line for line in commands
                  if re.search(r"build\.py\s+build", line) and "js-lite" in line]
        self.assertEqual(len(builds), 1,
                         "the row must be one build.py build call for js-lite")
        build = builds[0]
        self.assertRegex(build, r"--platform\s+wasm32",
                         "the row must target the wasm32 platform")
        self.assertRegex(build, r"--lang\s+js-lite",
                         "the row must build the js-lite binding")
        self.assertRegex(build, r"\s--strict\b",
                         "without --strict a force-enabled row would skip, not fail")
        for command in commands:
            self.assertIsNone(_TEST_COMMAND.search(command),
                              "an unscheduled row must not claim a test/case gate")


class TierBJavaDesktopCellTest(unittest.TestCase):
    """Plan §7 P5-F, language `java`: a Tier B cell that was EXECUTED here.

    Measured on windows-x64 2026-11-08:
      `test --lang java --e2e-langs java --strict` -> exit 0;
      report summary `{"pass": 14, "fail": 0, "skip": 0, "na": 4}`, the four `na`
      cases (C09/C13/C15/C16) each carrying their concrete reason.

    The cell is claimed ONLY on windows-x64: the other E2E rows bring no JDK 22,
    and the sample's `.cmd` route exists because the measured host is Windows —
    the macOS agents claim `java` in `.woodpecker`, but nothing here measured it
    there, so no test may treat that as a pass.

    Two defects the measurement exposed are pinned below so neither can regress:
    the wrapper's dispatch used `h.invoke(args)`, which binds an `Object[]` as ONE
    argument (C02 threw ClassCastException), and the JVM took a same-named ONNX
    Runtime ahead of PATH (Windows searches the app dir and System32 first), so the
    runner has to bind the declared runtime by absolute path.
    """

    JAVA_ROWS = {"windows-x64"}

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def _sample_dir(self):
        match = re.search(r'"java":\s*"([^"]+)"', self._read("scripts/build.py"))
        self.assertIsNotNone(match, "SAMPLE_DIRS must map java to a sample")
        return match.group(1)

    def test_sample_route_exists(self):
        sample = SDK_ROOT / "samples" / self._sample_dir()
        self.assertTrue((sample / "SampleMacJavaTest.java").is_file())
        self.assertTrue((sample / "run.sh").is_file(), "%s/run.sh" % sample)
        self.assertTrue((sample / "run.cmd").is_file(), "%s/run.cmd" % sample)

    def test_runners_bind_the_declared_runtime_from_stage(self):
        # No module-location variable may decide which ONNX Runtime the JVM
        # binds. The harness supplies --lib-dir; the wrapper resolves from it.
        build = self._read("scripts/build.py")
        self.assertNotIn("KYLIN_ORT_LIBDIR", build)

        sample = SDK_ROOT / "samples" / self._sample_dir()
        cmd = (sample / "run.cmd").read_text(encoding="utf-8")
        sh = (sample / "run.sh").read_text(encoding="utf-8")
        for text, name in ((cmd, "run.cmd"), (sh, "run.sh")):
            self.assertNotIn("KYLIN_ORT_LIBDIR", text, name)
            self.assertNotIn("kylin.ocr.runtime.lib", text, name)
            # A crash log landing in the repo tree is a hygiene violation, so the
            # runners aim the JVM's error file at the temp dir.
            self.assertIn("-XX:ErrorFile=", text, name)
        self.assertIn("%*", cmd, "run.cmd passes --lib-dir through")
        self.assertIn('"$@"', sh, "run.sh passes --lib-dir through")

        wrapper = self._read(
            "wrappers/java/src/main/java/tech/kylinlab/kylin/ocr/KylinOcr.java")
        self.assertIn("preloadDeclaredRuntime(resolved)", wrapper)
        self.assertIn("private static void preloadDeclaredRuntime(String libDir)",
                      wrapper)
        self.assertIn("runtimeFileNames()", wrapper)
        self.assertIn('"onnxruntime.dll"', wrapper)
        self.assertNotIn("System.getenv", wrapper,
                         "the wrapper must not resolve modules from the environment")

    def test_wrapper_dispatches_the_argument_array(self):
        wrapper = self._read(
            "wrappers/java/src/main/java/tech/kylinlab/kylin/ocr/KylinOcr.java")
        self.assertIn("(T) h.invokeWithArguments(args)", wrapper)
        # The comment above `call` QUOTES the broken spelling; only code counts.
        code = "\n".join(line for line in wrapper.splitlines()
                         if not line.lstrip().startswith(("*", "//")))
        self.assertNotIn("h.invoke(args)", code,
                         "`h.invoke(args)` binds the Object[] as one argument (C02)")
        self.assertIn("System.load", code)
        self.assertIn('"kylin.ocr.runtime.lib"', code)
        # The preload is useless unless it resolves BEFORE the core is loaded.
        self.assertLess(code.index("preloadDeclaredRuntime(resolved);"),
                        code.index('SymbolLookup.libraryLookup(findLib("kylin_ocr"'),
                        "the declared runtime must bind before the core is opened")

    def test_release_matrix_claims_java_only_on_the_measured_row(self):
        native = _github_jobs(self._read(".github/workflows/release.yml"))["build-native"]
        rows = _matrix_rows(native)
        claimed = {platform for platform, row in rows.items()
                   if "java" in [token.strip()
                                 for token in row.get("e2e-langs", "").split(",")]}
        self.assertEqual(claimed, self.JAVA_ROWS,
                         "java ran on windows-x64 only; every other row is unmeasured")
        for platform, row in rows.items():
            if row.get("e2e") == "true":
                self.assertIn("cpp", [token.strip()
                                      for token in row.get("e2e-langs", "").split(",")],
                              "%s: an E2E row must still claim cpp" % platform)
        self.assertIn("--e2e-langs ${{ matrix.e2e-langs }}", _fold_commands(native),
                      "the E2E gate must use the per-row language set")

    def test_release_gate_provisions_the_toolchain_and_aligns_the_runtime(self):
        text = self._read(".github/workflows/release.yml")
        # Scope to the two java steps: asserting a bare `matrix.e2e == true` would be
        # satisfied by the pre-existing koffi/E2E-gate steps and prove nothing.
        start = text.index("Provision JDK 22")
        end = text.index("E2E gate (scripts/build.py test)")
        self.assertLess(start, end, "the JDK must be provisioned before the gate")
        java_steps = text[start:end]
        # `javac --release 22` needs JDK 22 (final FFM); no row ships it preinstalled.
        self.assertEqual(
            java_steps.count("matrix.e2e == true && "
                             "contains(matrix.e2e-langs, 'java')"), 2,
            "both java steps need the row AND the language guard")
        self.assertIn("contains(matrix.e2e-langs, 'java') && runner.os == 'Windows'",
                      java_steps, "the runtime swap is Windows-only")
        self.assertIn("actions/setup-java@v4", java_steps)
        self.assertRegex(java_steps, r"java-version:\s*'22'")
        # Temurin 22 bundles an old msvcp140.dll in bin/, which shadows System32 for
        # every native dependency and fails ONNX Runtime's DllMain (Win32 1114).
        self.assertIn("msvcp140.dll", java_steps)


# `build` (not `test`/`package`) is the subcommand that STAGES an asset. The
# invocation spellings cover all three lanes (`scripts/build.py`, `$SCRIPT`,
# `%SCRIPT%`) so a producer cannot hide behind a different call form.
_BUILD_COMMAND = re.compile(
    r"(?:scripts[\\/]build\.py|%SCRIPT%|\$\{?SCRIPT\}?)\"?\s+build\b")

# `--lang node` stages the store's `ts-any` slot and `--lang js-lite` stages
# `wasm-any`; every other `-any` binding keeps its language name.
_ANY_STORE_TOKEN = {"node": "ts", "js-lite": "wasm"}

# TODO-006: the two mobile bindings are the PLATFORM-BOUND exception — their
# deliverable carries the core (Android loads native code from the APK's
# jniLibs; a HAP from its own package), so the store slot composes the language
# with the platform (`kotlin-android-arm64`, `arkts-ohos-arm64`) instead of the
# usual `<token>-any`.
_COMPOSITE_STORE_SLOTS = frozenset({"kotlin", "arkts"})


def _build_commands(text):
    """Every `… build …` command in a lane, one per folded logical line."""
    return [command for command in _fold_commands(text).splitlines()
            if _BUILD_COMMAND.search(command)]


def _row_langs(row):
    """A matrix row's `langs` — the languages ITS build call stages.

    Rows written before TODO-006 do not carry the key; the native-only build is
    exactly the cpp core, so the default keeps those rows honest.
    """
    value = (row.get("langs") or "").strip()
    if not value:
        return ["cpp"]
    return [token.strip() for token in value.split(",") if token.strip()]


def _slots_for(langs, platforms):
    """Slots a lang list stages on ONE platform set (pairing helper)."""
    slots = []
    for language in langs:
        if language == "cpp":
            slots.extend(platforms)
        elif language in _COMPOSITE_STORE_SLOTS:
            slots.extend("%s-%s" % (language, platform) for platform in platforms)
        else:
            slots.append(_ANY_STORE_TOKEN.get(language, language) + "-any")
    return slots


def _command_slots(command, matrix_platforms=(), matrix_rows=None):
    """The store slots one `build.py build` call stages.

    Derived from the build path, not from a wish: `cpp` emits the per-platform
    native core named by `--platform` (so `${{ matrix.platform }}` expands over
    the job's matrix rows), while every `-any` language stages a
    platform-INDEPENDENT `<token>-any` asset whichever host runs it.

    TODO-006: when `--lang` carries a `${{ matrix.langs }}` literal (the GitHub
    native rows), the expansion is PER ROW — each row's own `langs` pair with
    the row's own platform, so no bogus `kotlin-darwin-arm64` cross-product is
    invented. `matrix_rows` (the `_matrix_rows` map) wins when passed;
    `matrix_platforms` (plain names) backs callers that only know the platform
    list, e.g. an explicit `--lang cpp,kotlin` Woodpecker row pairing with its
    explicit `--platform`. A `{{`-templated language seen WITHOUT matrix rows is
    skipped — pairing it would be guesswork, and a guessed slot is exactly the
    simulated coverage the completeness gap tests exist to catch.
    """
    languages = _flag_values(command, "--lang")
    platforms = []
    for value in _flag_values(command, "--platform"):
        if "{{" in value:               # `${{ matrix.platform }}` -> the matrix rows
            platforms.extend(matrix_platforms)
        else:
            platforms.append(value)
    if any("{{" in language for language in languages):
        if not matrix_rows:
            return []                   # a templated langs we cannot see = pair nothing
        return [slot
                for platform, row in matrix_rows.items()
                for slot in _slots_for(_row_langs(row), [platform])]
    return _slots_for(languages, platforms)


def _slots_from_text(text):
    """Slots a single lane file's build commands stage."""
    slots = []
    for command in _build_commands(text):
        slots.extend(_command_slots(command))
    return slots


def _github_publish_slots(text):
    """Slots every asset-producing job of a GitHub workflow hands over.

    A job is a producer when a STEP uploads `build/dist` — the same artifact the
    publisher downloads — so `test`/`notify`/`mirror` jobs (which never upload)
    cannot be mistaken for producers. Match the `uses:` line, not the substring:
    the publisher's prose mentions `upload-artifact` when it explains why the
    copies are deleted.
    """
    slots = []
    for block in _github_jobs(text).values():
        if not re.search(r"(?m)^\s*(?:- )?uses:\s*actions/upload-artifact@", block):
            continue
        for command in _build_commands(block):
            slots.extend(_command_slots(command, matrix_rows=_matrix_rows(block)))
    return slots


class ReleaseTrackCompletenessTest(unittest.TestCase):
    """R-17: every publishing track must be able to produce the REQUIRED slot set.

    `_assert_release_completeness()` fails `publish --strict` on any missing
    non-blocked slot, so a track whose builders stage only a subset can never
    release. These cases pin the lane side of that contract: the union of every
    producer on a track must EQUAL `EXPECTED_RELEASE_SLOTS - BLOCKED_RELEASE_SLOTS`.
    Both directions are asserted — a missing slot means the track cannot publish,
    an extra slot means a producer is staging something the gate rejects (the
    blocked `wasm-any`, or a bogus `any` platform).
    """

    def _required(self):
        return {slot for slot in build.EXPECTED_RELEASE_SLOTS
                if slot not in build.BLOCKED_RELEASE_SLOTS}

    def _assert_track_covers(self, slots, track):
        required = self._required()
        produced = set(slots)
        self.assertEqual(sorted(required - produced), [],
                         "%s cannot stage required slot(s) %s; a release on this "
                         "track would fail the completeness gate" %
                         (track, sorted(required - produced)))
        self.assertEqual(sorted(produced - required), [],
                         "%s stages slot(s) outside the required set %s" %
                         (track, sorted(produced - required)))

    def _read(self, rel):
        return (SDK_ROOT / rel).read_text(encoding="utf-8")

    def test_macos_workflows_install_e2e_deps_with_pep668_opt_in(self):
        # kylin-mac's `python3` is the Homebrew keg (PEP 668 externally-managed)
        # and the agent env sets PYTHONNOUSERSITE=1, which makes `pip install
        # --user` fail even with --break-system-packages. macOS workflows must
        # install into an isolated target directory instead.
        for rel in (".woodpecker/ci-macos.yaml", ".woodpecker/release-macos.yaml"):
            with self.subTest(workflow=rel):
                lines = [line for line in self._read(rel).splitlines()
                         if "pip install" in line and "pillow numpy" in line]
                self.assertTrue(lines, "%s: no pillow/numpy install line" % rel)
                for line in lines:
                    self.assertIn("--break-system-packages", line,
                                  "%s: PEP 668 opt-in missing: %s" % (rel, line))
                    self.assertNotIn("--user", line,
                                     "%s: --user is disabled by PYTHONNOUSERSITE: %s" % (rel, line))
                    self.assertIn("--target", line,
                                  "%s: expected isolated --target install: %s" % (rel, line))

    def test_windows_workflows_enable_python_utf8_mode(self):
        # The Windows agent's Python defaults to GBK. KylinArtifacts' kyart.py
        # decodes `gh api` release metadata with subprocess.run(..., text=True),
        # which fails on UTF-8 bytes unless Python UTF-8 mode is enabled.
        for rel in (".woodpecker/ci-windows.yaml",
                    ".woodpecker/release-windows.yaml",
                    ".woodpecker/ci-ohos.yaml"):
            with self.subTest(workflow=rel):
                self.assertRegex(self._read(rel),
                                 r'(?m)^\s+PYTHONUTF8:\s*"1"\s*$')

    def test_release_workflows_route_github_asset_downloads_through_local_proxy(self):
        # The release builders' KylinMask pulls download ~10 MB release assets
        # via `gh api`; direct GitHub routing stalls/times out (macOS) or is
        # unreachable (Windows), so both must route through the host's local
        # proxy while keeping Gitee direct.
        mac = self._read(".woodpecker/release-macos.yaml")
        self.assertIn('export HTTPS_PROXY="http://127.0.0.1:7897"', mac)
        self.assertIn('export HTTP_PROXY="http://127.0.0.1:7897"', mac)
        self.assertIn('export NO_PROXY="localhost,127.0.0.1,192.168.3.0/24,gitee.com"', mac)
        self.assertLess(
            mac.index('export HTTPS_PROXY="http://127.0.0.1:7897"'),
            mac.index("if python3 scripts/pull-kylinmask.py"))

        win = self._read(".woodpecker/release-windows.yaml")
        self.assertIn('set "HTTPS_PROXY=http://127.0.0.1:7897"', win)
        self.assertIn('set "HTTP_PROXY=http://127.0.0.1:7897"', win)
        self.assertIn('set "NO_PROXY=localhost,127.0.0.1,gitee.com"', win)
        self.assertLess(
            win.index('set "HTTPS_PROXY=http://127.0.0.1:7897"'),
            win.index('cmd /c "python scripts/pull-kylinmask.py'))

    def test_windows_workflows_check_kylinmask_linux_slice_at_address_slug(self):
        # The published KylinMask package uses lib/<slug>/ layout; the linux-x64
        # slice lives at lib/linux-x64/libkylinmask.so, not the flat lib/.
        for rel in (".woodpecker/release-windows.yaml",
                    ".woodpecker/ci-windows.yaml"):
            with self.subTest(workflow=rel):
                win = self._read(rel)
                self.assertIn(
                    r"if not exist vendor-kylinmask-linux\pkg\lib\linux-x64\libkylinmask.so",
                    win)
                self.assertNotIn(
                    r"if not exist vendor-kylinmask-linux\pkg\lib\libkylinmask.so", win)

    def test_apple_and_other_cross_builds_never_probe_host_curl(self):
        # Optional libkylin_cloud must not link a host libcurl into an Apple
        # cross target (darwin-arm64 from x86_64, iOS sysroots) or any other
        # cross target; otherwise the link fails on foreign-arch _curl_* symbols.
        cmake = self._read("core/local/CMakeLists.txt")
        self.assertIn("set(KYLIN_CURL_SEARCH TRUE)", cmake)
        self.assertIn('if(NOT CMAKE_SYSTEM_NAME STREQUAL "Darwin" OR', cmake)
        self.assertIn('CMAKE_OSX_SYSROOT', cmake)
        self.assertIn('_kylin_osx_sysroot_lower MATCHES "(iphone|appletv|watch|xr)"', cmake)
        self.assertIn("CMAKE_OSX_ARCHITECTURES", cmake)
        self.assertIn("CMAKE_HOST_SYSTEM_PROCESSOR", cmake)
        self.assertIn("elseif(NOT WIN32 AND CMAKE_CROSSCOMPILING)", cmake)
        self.assertIn("if(KYLIN_CURL_SEARCH)\n    find_package(CURL QUIET)", cmake)

    # BOTH GitHub publishing paths: the official track (`release.yml`) and the
    # pre-release/QA track (`ci.yml`). Both end in `publish --strict`, so both are
    # held to the same completeness contract.
    PUBLISHING_WORKFLOWS = (".github/workflows/release.yml",
                            ".github/workflows/ci.yml")

    def test_github_publish_tracks_produce_every_required_slot(self):
        for rel in self.PUBLISHING_WORKFLOWS:
            with self.subTest(track=rel):
                self._assert_track_covers(_github_publish_slots(self._read(rel)), rel)

    def test_woodpecker_release_track_produces_every_required_slot(self):
        slots = []
        for path in sorted((SDK_ROOT / ".woodpecker").glob("release-*.yaml")):
            if path.name in ("release-hub.yaml", "release-verify.yaml"):
                continue        # the hub publishes; verify-gate builds nothing
            slots.extend(_slots_from_text(path.read_text(encoding="utf-8")))
        self._assert_track_covers(slots, "Woodpecker release")

    def test_a_track_that_cannot_produce_a_slot_is_missing_it(self):
        # Mutation: drop ONE language from the Woodpecker producer. The mutation
        # must add exactly that slot to what the macOS lane cannot cover (the
        # Windows lane owns the other three, so the baseline is not empty).
        text = self._read(".woodpecker/release-macos.yaml")
        baseline = self._required() - set(_slots_from_text(text))
        mutated = text.replace(
            "--lang cpp,dart,python,rust,go,node,swift,java",
            "--lang cpp,dart,python,rust,go,node,swift", 1)
        self.assertNotEqual(mutated, text,
                            "mutation did not apply — update the literal it targets")
        missing = self._required() - set(_slots_from_text(mutated))
        self.assertEqual(missing - baseline, {"java-any"},
                         "dropping java must leave exactly java-any unproduced")

    def test_a_track_missing_a_host_route_is_detected(self):
        # Mutation: send the iOS core to a different host slug. ios-arm64 is then
        # produced by nobody, which is exactly the R-17 partial-release shape.
        text = self._read(".woodpecker/release-macos.yaml")
        baseline = self._required() - set(_slots_from_text(text))
        mutated = text.replace(
            "build --platform ios-arm64 --lang cpp",
            "build --platform android-arm64 --lang cpp", 1)
        self.assertNotEqual(mutated, text,
                            "mutation did not apply — update the literal it targets")
        missing = self._required() - set(_slots_from_text(mutated))
        self.assertEqual(missing - baseline, {"ios-arm64"},
                         "a lost host route must surface as the missing slot")

    def test_github_language_removal_is_detected(self):
        mutated = self._read(".github/workflows/release.yml").replace(
            "--lang dart,python,rust,go,node",
            "--lang python,rust,go,node", 1)
        self.assertNotEqual(mutated, self._read(".github/workflows/release.yml"),
                            "mutation did not apply — update the literal it targets")
        missing = self._required() - set(_github_publish_slots(mutated))
        self.assertEqual(missing, {"dart-any"})

    def test_github_matrix_row_removal_is_detected(self):
        text = self._read(".github/workflows/release.yml")
        start = text.index("          - platform: ios-arm64")
        end = text.index("          - platform:", start + 1)
        mutated = text[:start] + text[end:]
        missing = self._required() - set(_github_publish_slots(mutated))
        self.assertEqual(missing, {"ios-arm64"},
                         "removing a native matrix row must surface as a missing slot")

    def test_host_specific_languages_are_routed_not_bolted_on(self):
        # R-17: the `-any` packages are platform-independent, but their TOOLCHAINS
        # are not: `swift-any` needs a Swift toolchain to validate its SwiftPM
        # manifest (a toolchain-less host silently SKIPS that check), and `java-any`
        # is a COMPILED jar needing `javac --release 22`. Both publishing workflows
        # therefore route them to the macOS producer instead of bolting them onto
        # ubuntu — one properly-toolchained host, not two half-provisioned ones.
        for rel, publish_job in ((".github/workflows/release.yml", "publish-release"),
                                 (".github/workflows/ci.yml", "publish-test-package")):
            with self.subTest(track=rel):
                jobs = _github_jobs(self._read(rel))
                ubuntu = _flag_values(
                    _fold_commands(jobs["build-test-package"]), "--lang")
                self.assertNotIn("swift", ubuntu)
                self.assertNotIn("java", ubuntu)
                apple = [block for block in jobs.values()
                         if re.search(r"(?m)^\s*(?:- )?uses:\s*actions/upload-artifact@",
                                      block)
                         and re.search(r"runs-on:\s*macos", block)
                         and {"swift", "java"} <= set(
                             _flag_values(_fold_commands(block), "--lang"))]
                self.assertTrue(
                    apple, "%s: no macOS producer stages swift-any + java-any" % rel)
                self.assertIn("actions/setup-java@v4", apple[0],
                              "%s: the macOS producer must provision JDK 22" % rel)
                self.assertRegex(apple[0], r"java-version:\s*'22'")
                # ...and the publisher must wait for it, or `publish --strict` runs
                # with those two slots missing.
                self.assertRegex(jobs[publish_job],
                                 r"needs:\s*\[[^\]]*build-any-apple")

    def test_woodpecker_hub_release_publish_is_idempotent_and_splits_gitee_assets(self):
        # Pipeline #82 failed after GitHub succeeded: the hub Gitee mirror had no
        # split for Gitee's 100MB per-file cap (data-any is 126MB) and treated an
        # existing release as complete instead of resuming missing assets. The
        # rerun also needs the GitHub step to verify/skip an immutable existing
        # release rather than failing release create with already_exists.
        hub = self._read(".woodpecker/release-hub.yaml")
        self.assertIn('if gh release view "$TAG" --repo "$GITHUB_APP_REPO"', hub)
        self.assertIn('already exists with all', hub)
        self.assertIn('SKIP_GH_CREATE=1', hub)
        self.assertNotIn('skipping create."\n          exit 0', hub)
        self.assertIn('SPLIT_DIR=/tmp/gitee-split', hub)
        self.assertIn('PART_BYTES=$((95 * 1024 * 1024))', hub)
        self.assertIn('already exists (id $RELEASE_ID) — resuming', hub)
        self.assertIn('RELEASES_PAGES="$${RELEASES_PAGES}$${PAGE_RELEASES}"', hub)
        self.assertNotIn('already exists — nothing to mirror', hub)


class SourceBindingProducerLaneTest(unittest.TestCase):
    """P5-D: the `-any` producer lane must actually emit `swift-any` / `java-any`.

    Declaring the languages in `scripts/build.py` is not enough — an asset nobody
    builds never reaches the store. These cases pin the producing lane, and pin the
    retired shape: `java-any` is a compiled jar, so a `java-any.tar.gz` reference
    (the old source-only stand-in) must not reappear anywhere.
    """

    def test_the_any_producer_lane_builds_swift_and_java(self):
        # R-17 splits the platform-independent `-any` producers by HOST (swift needs
        # a Swift toolchain, java a JDK 22), so this is a UNION over every lane's
        # build commands rather than one "the producer" command. It still fails if
        # a refactor drops a language from every lane, and it does not care which
        # host stages it: an `-any` asset is the same file wherever it is produced.
        produced = set()
        focused = set()
        for path in _lane_files():
            for command in _build_commands(path.read_text(encoding="utf-8")):
                languages = set(_flag_values(command, "--lang"))
                produced.update(languages)
                if languages & {"rust", "go", "node"}:
                    focused.update(languages & {"swift", "java"})
        for language in ("rust", "go", "node", "swift", "java"):
            self.assertIn(language, produced,
                          "no lane stages %s-any (P5-D/R-17)" % language)
        self.assertTrue(focused,
                        "the source-assembled `-any` producer must also stage the "
                        "swift/java packages of the same group")

    def test_no_lane_or_doc_keeps_a_java_source_tarball_standin(self):
        offenders = []
        for path in list(_lane_files()) + [
                SDK_ROOT / "scripts" / "README.md",
                SDK_ROOT / "scripts" / "build.py",
                SDK_ROOT / "wrappers" / "README.md"]:
            if path.is_file() and "java-any.tar.gz" in path.read_text(
                    encoding="utf-8", errors="replace"):
                offenders.append(str(path.relative_to(SDK_ROOT)))
        self.assertEqual([], offenders,
                         "java-any is a COMPILED jar (P5-D); a source tarball "
                         "stand-in is the retired behaviour")


if __name__ == "__main__":
    unittest.main(verbosity=2)
