"""Cross-language E2E harness (plan §4.2 / §5).

Owns three things and nothing else:
  1. fixture preparation (identical bytes for every language),
  2. invoking ONE language sample as the runner,
  3. comparing its JSON with the golden capture.

It never implements OCR and never substitutes for a missing runner: with no
`--sample` binary it exits non-zero (R-12), and `--strict` turns every skip into
a failure so CI cannot report green when nothing ran.

Usage:
    python test/e2e/run_e2e.py --sample build/windows-x64/release/obj/sample/bin/sampleLinuxCppTest \
        --models core/local/models --lib-dir build/windows-x64/release/lib \
        --golden test/e2e/golden.json --out build/windows-x64/release/test/e2e/cpp.json
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import cases  # noqa: E402  (local module, loaded after sys.path setup)
import fixtures  # noqa: E402

SCHEMA = "kylinocr-e2e/v1"
GOLDEN_SCHEMA = "kylinocr-e2e-golden/v1"
REPORT_SCHEMA = "kylinocr-e2e-report/v1"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_NO_RUNNER = 2


def _loader_env(lib_dir, extra_dirs=()):
    """Prepend the staged lib dir (and declared runtime dirs) to the loader path.

    This is a harness convenience for the in-tree gate. C15 (packaged
    consumption) is the case that proves the shipped asset needs no such help.
    """
    env = dict(os.environ)
    directories = [str(lib_dir)] if lib_dir else []
    directories.extend(str(directory) for directory in extra_dirs if directory)
    if not directories:
        return env
    value = os.pathsep.join(directories)
    if sys.platform == "win32":
        env["PATH"] = value + os.pathsep + env.get("PATH", "")
    elif sys.platform == "darwin":
        env["DYLD_LIBRARY_PATH"] = value + os.pathsep + env.get("DYLD_LIBRARY_PATH", "")
    else:
        env["LD_LIBRARY_PATH"] = value + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    return env


def _run_sample(args):
    if not os.path.isfile(args.sample):
        print("e2e: no runner at %s (the sample is the runner; run "
              "`scripts/build.py build --lang cpp` first)" % args.sample,
              file=sys.stderr)
        return None, EXIT_NO_RUNNER
    # The runner's own JSON is kept beside the harness report, never overwritten
    # by it: the raw output is the evidence a golden mismatch is diagnosed from.
    out_path = Path(args.out).with_name(Path(args.out).stem + ".raw.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # A capture from an earlier run must never be graded as this run's result:
    # a runner that dies at load time (e.g. 0xC0000135) writes nothing, and
    # reusing the previous JSON would turn a broken load into a green verdict.
    if out_path.exists():
        out_path.unlink()
    command = [
        args.sample,
        "--fixtures", str(args.fixtures),
        "--models", str(args.models),
        "--lib-dir", str(args.lib_dir),
        "--out", str(out_path),
        "--threads", str(args.threads),
    ]
    print("e2e: running %s" % " ".join(command), file=sys.stderr)
    completed = subprocess.run(command,
                               env=_loader_env(args.lib_dir, args.loader_dir),
                               check=False)
    # The runner's contract: 0 = all cases pass, 3 = cases failed (JSON still
    # written), 2 = usage/load failure (no trustworthy JSON). Anything else,
    # including a Windows loader failure such as 0xC0000135, is infrastructure.
    if completed.returncode not in (0, 3):
        print("e2e: the runner could not complete (%d) — this is a load/usage "
              "failure, not a case result" % completed.returncode, file=sys.stderr)
        return None, EXIT_FAIL
    if not out_path.is_file():
        print("e2e: the runner wrote no JSON at %s" % out_path, file=sys.stderr)
        return None, EXIT_FAIL
    try:
        return json.loads(out_path.read_text(encoding="utf-8")), EXIT_OK
    except json.JSONDecodeError as error:
        print("e2e: invalid runner JSON: %s" % error, file=sys.stderr)
        return None, EXIT_FAIL


def _validate_inventory(raw):
    """Reject a runner that omits required cases or invents unknown ones."""
    reported = [case.get("id") for case in raw.get("cases", [])]
    if len(reported) != len(set(reported)):
        return ["duplicate case id in the runner output"]
    unknown = [case_id for case_id in reported if case_id not in cases.case_ids()]
    if unknown:
        return ["runner reported unknown case id(s): %s" % unknown]
    missing = [case_id for case_id in cases.PHASE0_REQUIRED if case_id not in reported]
    if missing:
        return ["runner omitted required case(s): %s" % ", ".join(missing)]
    return []


def _golden_case(golden, case_id):
    return (golden.get("cases") or {}).get(case_id)


def _compare_with_golden(raw_case, golden_case):
    """Return a list of mismatches for one case (empty = agrees with golden)."""
    detail = raw_case.get("detail") or {}
    case_id = raw_case.get("id")
    mismatches = []
    if not golden_case:
        return mismatches
    if case_id == "C01":
        if golden_case.get("libraries") != detail.get("libraries"):
            mismatches.append("library count differs from golden")
        if golden_case.get("symbols") != detail.get("symbols"):
            mismatches.append("resolved symbol count differs from golden")
    elif case_id in ("C02", "C03"):
        if golden_case.get("orientation") != detail.get("orientation"):
            mismatches.append("orientation differs from golden")
    elif case_id == "C04":
        # Plan §5.2 C04: `count >= golden.minBoxes`, not a +/- window.
        if detail.get("count", 0) < golden_case.get("minBoxes", 0):
            mismatches.append("box count %s below golden minBoxes %s"
                              % (detail.get("count"), golden_case.get("minBoxes")))
    elif case_id == "C05":
        if detail.get("text") != golden_case.get("text"):
            mismatches.append("recognized line differs from golden")
        if abs(detail.get("confidence", 0.0)
               - golden_case.get("confidence", 0.0)) > 1e-3:
            mismatches.append("confidence differs from golden by > 1e-3")
    elif case_id == "C06":
        expected = golden_case.get("fixtures") or {}
        actual = {item.get("name"): (item.get("result") or {})
                  for item in detail.get("fixtures", [])}
        for name, expected_result in expected.items():
            got = actual.get(name)
            if got is None:
                mismatches.append("fixture '%s' missing from runner output" % name)
                continue
            if got.get("text") != expected_result.get("text"):
                mismatches.append("fixture '%s' text differs from golden" % name)
            expected_blocks = expected_result.get("blocks", 0)
            tolerance = max(1, int(round(expected_blocks * 0.1)))
            if abs(got.get("blocks", 0) - expected_blocks) > tolerance:
                mismatches.append("fixture '%s' block count %s outside +/-10%% "
                                  "of golden %s" % (name, got.get("blocks"),
                                                    expected_blocks))
            # Plan §5.2 C06: average confidence >= golden - 0.05.
            if got.get("avgConfidence", 0.0) < \
                    expected_result.get("avgConfidence", 0.0) - 0.05:
                mismatches.append("fixture '%s' confidence below golden - 0.05" % name)
    elif case_id == "C07":
        if golden_case.get("bytes") != detail.get("bytes"):
            mismatches.append("rotation byte count differs from golden")
    elif case_id == "C08":
        # The contract is "refused with a message", so the golden pins the
        # refusal flags; the message text itself is not a stable artifact.
        for key in ("ocrRefused", "detRefused"):
            if golden_case.get(key) != detail.get(key):
                mismatches.append("%s differs from golden" % key)
    elif case_id == "C09":
        # RSS growth is machine-dependent (allocator high-water mark), so the
        # golden pins the shape of the measurement, not the megabyte figure.
        for key in ("iterations", "warmup", "failures"):
            if golden_case.get(key) != detail.get(key):
                mismatches.append("%s differs from golden" % key)
    elif case_id == "C10":
        if golden_case.get("referenceBlocks") != detail.get("referenceBlocks"):
            mismatches.append("single-thread reference differs from golden")
    elif case_id == "C11":
        if golden_case.get("maxTextLen") != detail.get("maxTextLen"):
            mismatches.append("max text length differs from golden")
    elif case_id == "C12":
        if detail.get("firstText") != golden_case.get("firstText"):
            mismatches.append("first text differs from golden")
        if detail.get("detCount") != golden_case.get("detCount"):
            mismatches.append("det count differs from golden")
    elif case_id == "C17":
        if detail.get("text") != golden_case.get("text"):
            mismatches.append("deterministic text differs from golden")
    elif case_id == "C18":
        if golden_case.get("count") != detail.get("count"):
            mismatches.append("buffer count differs from golden")
    return mismatches


def capture_golden(raw):
    """Golden = the first wrapper to go green (R-10): cpp, at Phase 0."""
    golden = {"schema": GOLDEN_SCHEMA,
              "source": "%s@%s" % (raw.get("sample"), raw.get("platform")),
              "cases": {}}
    for case in raw.get("cases", []):
        detail = case.get("detail") or {}
        case_id = case.get("id")
        if case_id == "C04":
            # Recorded count is the floor: plan §5.2 C04 asserts count >= minBoxes.
            golden["cases"]["C04"] = {"minBoxes": detail.get("count")}
        elif case_id in ("C01", "C02", "C03", "C05", "C07", "C08", "C09",
                         "C10", "C11", "C12", "C17", "C18"):
            golden["cases"][case_id] = {key: detail.get(key) for key in
                                        ("libraries", "symbols", "orientation",
                                         "count", "text", "confidence", "bytes",
                                         "referenceBlocks", "maxTextLen",
                                         "detCount", "firstText", "ocrRefused",
                                         "detRefused", "iterations", "warmup",
                                         "failures")}
            golden["cases"][case_id] = {key: value for key, value
                                        in golden["cases"][case_id].items()
                                        if value is not None}
        elif case_id == "C06":
            golden["cases"][case_id] = {
                "fixtures": {item.get("name"): {
                    "text": item.get("result", {}).get("text"),
                    "blocks": item.get("result", {}).get("blocks"),
                    "avgConfidence": item.get("result", {}).get("avgConfidence"),
                } for item in detail.get("fixtures", [])}
            }
    return golden


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cross-language OCR E2E harness.")
    parser.add_argument("--sample", required=True,
                        help="path to the language sample executable (the runner)")
    parser.add_argument("--models", required=True,
                        help="model directory (cls/ det/ rec/ layout)")
    parser.add_argument("--lib-dir", required=True, help="staged core lib directory")
    parser.add_argument("--loader-dir", action="append", default=[],
                        help="extra runtime directory on the loader path "
                             "(e.g. ONNX Runtime); repeatable")
    parser.add_argument("--fixtures", default=str(fixtures.default_fixture_dir()),
                        help="fixture directory (rebuilt from test/core/testfiles)")
    parser.add_argument("--golden", default=str(HERE / "golden.json"))
    parser.add_argument("--out", required=True, help="report path")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--strict", action="store_true",
                        help="turn SKIP into FAIL (R-12)")
    parser.add_argument("--update-golden", action="store_true",
                        help="capture golden from this run (first green language)")
    parser.add_argument("--no-prep", action="store_true",
                        help="reuse the existing fixture directory")
    args = parser.parse_args(argv)
    # Absolute paths only: Windows ignores relative entries in PATH when it
    # resolves a DLL, which would make a perfectly good stage look unloadable.
    args.sample = str(Path(args.sample).resolve())
    args.models = str(Path(args.models).resolve())
    args.lib_dir = str(Path(args.lib_dir).resolve())
    args.loader_dir = [str(Path(directory).resolve()) for directory in args.loader_dir]
    args.fixtures = str(Path(args.fixtures).resolve())
    args.out = str(Path(args.out).resolve())
    args.golden = str(Path(args.golden).resolve())

    # R-12: a missing runner is detected BEFORE fixture prep so the harness never
    # needs Pillow/numpy on a host where nothing was built (and `--strict` fails
    # for the right reason: no runner, not a missing imaging dependency).
    if not os.path.isfile(args.sample):
        print("e2e: no runner at %s (the sample is the runner; run "
              "`scripts/build.py build --lang cpp` first)" % args.sample,
              file=sys.stderr)
        return EXIT_NO_RUNNER
    if not args.no_prep:
        fixtures.prepare(args.fixtures)
        print("e2e: fixtures prepared in %s" % args.fixtures, file=sys.stderr)

    raw, status = _run_sample(args)
    if raw is None:
        return status

    issues = []
    if raw.get("schema") != SCHEMA:
        issues.append("runner schema is %r, expected %r"
                      % (raw.get("schema"), SCHEMA))
    issues.extend(_validate_inventory(raw))

    golden_path = Path(args.golden)
    golden = {"cases": {}}
    if args.update_golden:
        golden = capture_golden(raw)
        golden_path.write_text(json.dumps(golden, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        print("e2e: golden captured -> %s" % golden_path, file=sys.stderr)
    elif golden_path.is_file():
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        if golden.get("schema") != GOLDEN_SCHEMA:
            issues.append("golden schema mismatch in %s" % golden_path)
    else:
        issues.append("golden not found at %s (run with --update-golden once, "
                      "then commit it)" % golden_path)

    reported = {case.get("id"): case for case in raw.get("cases", [])}
    results = []
    for case in cases.CASES:
        case_id = case["id"]
        if case["scope"] == "pipeline":
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "na",
                "reason": cases.PIPELINE_REASONS.get(case_id, "not applicable in this phase"),
            })
            continue
        raw_case = reported.get(case_id)
        if raw_case is None:
            results.append({"id": case_id, "name": case["name"], "scope": "sample",
                            "status": "fail", "reason": "case not reported by runner"})
            continue
        golden_case = _golden_case(golden, case_id)
        mismatches = _compare_with_golden(raw_case, golden_case)
        # A deleted golden entry must never turn into a silent pass, and neither
        # may an emptied one: C04/C06 compare against a nested value, so `{}`
        # or `{"fixtures": {}}`/`{"minBoxes": 0}` would otherwise pass vacuously.
        if case_id in cases.SAMPLE_REQUIRED and (
                not golden_case
                or (case_id == "C04" and not golden_case.get("minBoxes"))
                or (case_id == "C06" and not golden_case.get("fixtures"))):
            mismatches.append("golden has no entry for required case %s" % case_id)
        passed = raw_case.get("status") == "pass" and not mismatches
        reason = ""
        if raw_case.get("status") != "pass":
            reason = raw_case.get("error") or "sample reported fail"
        elif mismatches:
            reason = "; ".join(mismatches)
        results.append({
            "id": case_id, "name": case["name"], "scope": "sample",
            "status": "pass" if passed else "fail",
            "reason": reason,
        })

    for issue in issues:
        results.append({"id": "harness", "name": "harness contract", "scope": "harness",
                        "status": "fail", "reason": issue})

    pass_count = sum(1 for result in results if result["status"] == "pass")
    fail_count = sum(1 for result in results if result["status"] == "fail")
    na_count = sum(1 for result in results if result["status"] == "na")
    skip_count = sum(1 for result in results if result["status"] == "skip")
    if args.strict:
        fail_count += skip_count

    report = {
        "schema": REPORT_SCHEMA,
        "strict": bool(args.strict),
        "sample": raw.get("sample"),
        "language": raw.get("lang"),
        "platform": raw.get("platform"),
        "golden": str(golden_path),
        "cases": results,
        "summary": {"pass": pass_count, "fail": fail_count,
                    "skip": skip_count, "na": na_count},
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                              encoding="utf-8")

    for result in results:
        marker = {"pass": "PASS", "fail": "FAIL", "na": "n/a ", "skip": "SKIP"}
        print("e2e: [%s] %-4s %s%s" % (result["id"], marker.get(result["status"], "?"),
                                       result["name"],
                                       (" — " + result["reason"]) if result["reason"] else ""),
              file=sys.stderr)
    print("e2e: %d pass, %d fail, %d skip, %d na -> %s"
          % (pass_count, fail_count, skip_count, na_count, args.out), file=sys.stderr)
    return EXIT_OK if fail_count == 0 else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
