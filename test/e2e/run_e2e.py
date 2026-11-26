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
import atexit
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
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


def _runner_command(sample):
    """Return the argv prefix that launches ONE sample (plan §4.2).

    `--sample` is the language's entry point, so it may be a compiled binary, a
    Python module (launched with the active interpreter) or the sample's own
    `run.cmd` / `run.sh` wrapper. Every shape is launched the same way by the
    caller; nothing about the case contract depends on which one is used.
    """
    path = Path(sample)
    suffix = path.suffix.lower()
    if suffix == ".py":
        return [sys.executable, str(path)]
    if suffix in (".cmd", ".bat"):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(path)]
    if suffix == ".sh":
        return ["sh", str(path)]
    return [str(path)]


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
    command = _runner_command(args.sample) + [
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
        print("e2e: the runner wrote no JSON at %s (exit %d)"
              % (out_path, completed.returncode), file=sys.stderr)
        return None, EXIT_FAIL
    try:
        return json.loads(out_path.read_text(encoding="utf-8")), EXIT_OK
    except json.JSONDecodeError as error:
        print("e2e: invalid runner JSON: %s" % error, file=sys.stderr)
        return None, EXIT_FAIL


def _validate_inventory(raw, expected_lang=None):
    """Reject a runner that omits required cases or invents unknown ones."""
    lang = raw.get("lang")
    if expected_lang and lang != expected_lang:
        # The runner declares its language; the gate must not let it declare a
        # language with weaker obligations than the one it is actually grading.
        return ["runner reported lang=%r but %r was requested"
                % (lang, expected_lang)]
    reported = [case.get("id") for case in raw.get("cases", [])]
    if len(reported) != len(set(reported)):
        return ["duplicate case id in the runner output"]
    unknown = [case_id for case_id in reported if case_id not in cases.case_ids()]
    if unknown:
        return ["runner reported unknown case id(s): %s" % unknown]
    # Plan §5.2: cpp owns C09 (lifecycle/leak); wrapper languages own the shared
    # set plus the det/rec-dependent cases. Requiredness is per-language, never
    # narrowed by what the runner chose to report.
    missing = [case_id for case_id in cases.required_for(lang)
               if case_id not in reported]
    if missing:
        return ["runner omitted required case(s): %s" % ", ".join(missing)]
    return []


def _compare_with_peers(raw, peers):
    """C13 — cross-language agreement (plan §5.2).

    Every language must produce the SAME observable result as its peers, so the
    comparison is against the runner's own siblings, not only against the golden:
    two languages can both drift while each still "passes" its own tolerance.
    A peer that did not report a required case is a failure, not a silent skip —
    otherwise a truncated capture would make C13 vacuously green.
    """
    actual = {case.get("id"): (case.get("detail") or {})
              for case in raw.get("cases", [])}
    problems = []
    for peer_path, peer in peers:
        peer_lang = peer.get("lang")
        if not peer_lang or peer_lang == raw.get("lang"):
            problems.append("%s: peer is not a different language (%r)"
                            % (peer_path, peer_lang))
            continue
        peer_cases = {case.get("id"): (case.get("detail") or {})
                      for case in peer.get("cases", [])}
        missing = [case_id for case_id in cases.required_for(peer_lang)
                   if case_id not in peer_cases]
        if missing:
            problems.append("%s: peer %s did not report %s"
                            % (peer_path, peer_lang, ", ".join(missing)))
            continue
        problems.extend(_compare_pair(actual, peer_cases, peer_lang))
    return problems


def _compare_pair(actual, peer_cases, peer_lang):
    problems = []

    def note(case_id, message):
        problems.append("C13 vs %s %s: %s" % (peer_lang, case_id, message))

    def value(case_id, key):
        """A key the peer reported must exist on both sides to be compared."""
        peer_detail = peer_cases.get(case_id, {})
        own_detail = actual.get(case_id, {})
        if key not in peer_detail:
            note(case_id, "'%s' missing from the peer's detail" % key)
            return None
        if key not in own_detail:
            note(case_id, "'%s' missing from this language's detail" % key)
            return None
        return own_detail[key], peer_detail[key]

    for case_id, key in (("C02", "orientation"), ("C03", "orientation"),
                         ("C07", "bytes"), ("C04", "count"), ("C04", "inBounds"),
                         ("C05", "text"), ("C17", "text")):
        pair = value(case_id, key)
        if pair and pair[0] != pair[1]:
            note(case_id, "%s differs (%r vs %r)" % (key, pair[0], pair[1]))
    for case_id, key, tolerance in (("C05", "confidence", 1e-3),
                                    ("C04", "minScore", 1e-3)):
        pair = value(case_id, key)
        if pair and abs(float(pair[0]) - float(pair[1])) > tolerance:
            note(case_id, "%s differs by more than %g" % (key, tolerance))
    peer_c06 = {item.get("name"): (item.get("result") or {})
                for item in peer_cases.get("C06", {}).get("fixtures", [])}
    own_c06 = {item.get("name"): (item.get("result") or {})
               for item in actual.get("C06", {}).get("fixtures", [])}
    if not peer_c06:
        note("C06", "the peer reported no fixture results")
    own_only = sorted(set(own_c06) - set(peer_c06))
    if own_only:
        note("C06", "fixtures missing from the peer: %s" % ", ".join(own_only))
    for name in sorted(peer_c06):
        peer_result = peer_c06[name]
        own_result = own_c06.get(name)
        if own_result is None:
            note("C06", "fixture '%s' missing from this language" % name)
            continue
        if own_result.get("text") != peer_result.get("text"):
            note("C06", "fixture '%s' text differs" % name)
        if own_result.get("blocks") != peer_result.get("blocks"):
            note("C06", "fixture '%s' block count differs (%s vs %s)"
                 % (name, own_result.get("blocks"), peer_result.get("blocks")))
        if abs(float(own_result.get("avgConfidence", 0.0))
               - float(peer_result.get("avgConfidence", 0.0))) > 1e-3:
            note("C06", "fixture '%s' confidence differs by > 1e-3" % name)
    return problems


def _probe_missing_core(args):
    """C14 — an empty lib dir must be a loud failure, never a language fallback.

    The probe invokes the SAME runner with an empty `--lib-dir` on ONE cheap case
    (C01). A sample may write a report here (a load failure is legitimately case
    C01's failure), so the assertion is on the CONTENT: nothing may pass, no OCR
    text may be produced, and the exit code must be non-zero. That is exactly the
    "no pure-language fallback" property — a sample that silently reimplemented
    decoding in its own language would report passes here.
    """
    with tempfile.TemporaryDirectory(prefix="kylinocr-c14-") as empty:
        # Control first: the SAME runner, the SAME case, the REAL lib dir. If the
        # control does not pass, a later failure cannot be attributed to the
        # missing core — that would let an unrelated crash (bad fixture path,
        # missing runtime DLL) masquerade as "no fallback".
        control_code, control_report, control_message = _probe_run(
            args, args.lib_dir, Path(empty) / "control.json",
            loader_lib_dir=args.lib_dir)
        if control_code != 0 or not control_report:
            return (False, "control run with the real core failed (exit %d: %s)"
                    % (control_code, control_message or "no report"), "")
        control_passed = [case.get("id") for case in control_report.get("cases", [])
                          if case.get("status") == "pass"]
        if "C01" not in control_passed:
            return (False, "control run did not pass C01, so C14 cannot be attributed",
                    control_message)
        probe_code, _, last_line = _probe_run(args, empty,
                                             Path(empty) / "missing-core.json")
        if probe_code == 0:
            return False, "the runner exited 0 with no core present", last_line
        if not (Path(empty) / "missing-core.json").is_file():
            # The loudest possible failure: the process could not even run.
            return (True, "", "the runner could not start without the core (%s)"
                    % (last_line or "no output"))
        try:
            probe = json.loads((Path(empty) / "missing-core.json")
                               .read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return False, "the runner wrote an unreadable report: %s" % error, last_line
        passed = [case.get("id") for case in probe.get("cases", [])
                  if case.get("status") == "pass"]
        if passed:
            return (False, "the runner passed %s with no core present"
                    % ", ".join(passed), last_line)
        produced = [case.get("id") for case in probe.get("cases", [])
                    if _detail_has_text(case.get("detail"))]
        if produced:
            return (False, "the runner produced OCR text with no core present (%s)"
                    % ", ".join(produced), last_line)
        return (True, "", "no case passed and no text was produced (%s)"
                % (last_line or "no case passed"))


def _detail_has_text(detail):
    """True when any OCR text (including nested C06 fixture results) was produced."""
    if isinstance(detail, dict):
        for key, item in detail.items():
            if key in ("text", "firstText") and isinstance(item, str) and item.strip():
                return True
            if _detail_has_text(item):
                return True
    elif isinstance(detail, list):
        return any(_detail_has_text(item) for item in detail)
    return False


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def _resolve_published(archive_path, pinned_sha256, pinned_version):
    """Verify a PUBLISHED slice and unpack it for C15 (plan §6.3).

    This is the harness side of the store round-trip: the bytes are pinned by a
    digest from the store manifest, the in-package `kylinocr.json` must agree
    with the pin, and every unpacked member must match its manifest digest
    ("frozen install"). Anything else is a defect, never a warning:

    * an unpinned archive cannot arm C15;
    * a digest that differs from the pin is a tampered/replaced download;
    * a member that differs from its manifest entry is a tampered package;
    * a member path escaping the extraction root is refused outright.

    Returns `(info, None)` on success and `(None, reason)` on failure.
    """
    archive = Path(archive_path)
    if not archive.is_file():
        return None, "published artifact %s does not exist" % archive
    if not pinned_sha256 or not _HEX64.match(pinned_sha256):
        return None, ("published artifact is unpinned: --published-sha256 must be "
                      "the 64-hex digest from the store manifest")
    if not pinned_version:
        return None, ("published artifact is unpinned: --published-version is "
                      "required before C15 may pass")
    actual = _sha256_file(archive)
    if actual != pinned_sha256.lower():
        return None, ("published artifact sha256 %s does not match the pinned %s "
                      "(tampered or replaced download)" % (actual, pinned_sha256.lower()))
    root = Path(tempfile.mkdtemp(prefix="kylinocr-c15-"))
    atexit.register(shutil.rmtree, str(root), True)
    try:
        with tarfile.open(archive, "r:*") as tar:
            for member in tar.getmembers():
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    return None, ("published artifact contains an unsafe path %r"
                                  % member.name)
                if not (member.isfile() or member.isdir()):
                    return None, ("published artifact contains a non-file member %r"
                                  % member.name)
            try:
                tar.extractall(root, filter="data")
            except TypeError:  # Python without the extraction filter
                tar.extractall(root)
    except (OSError, tarfile.TarError) as error:
        return None, "published artifact %s is not a readable archive: %s" % (archive, error)
    meta_path = next(iter(sorted(root.glob("kylinocr.json"))), None)
    if meta_path is None:
        meta_path = next(iter(sorted(root.glob("*/kylinocr.json"))), None)
    if meta_path is None:
        return None, "published artifact carries no kylinocr.json metadata"
    package_root = meta_path.parent
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, "published metadata is unreadable: %s" % error
    if meta.get("product") != "kylinocr":
        return None, ("published metadata names product %r, expected 'kylinocr'"
                      % meta.get("product"))
    if str(meta.get("version")) != str(pinned_version):
        return None, ("published artifact version %r does not match the pinned %r"
                      % (meta.get("version"), pinned_version))
    files = {str(entry.get("path")): str(entry.get("sha256") or "").lower()
             for entry in meta.get("files") or []}
    if not files:
        return None, "published metadata lists no files"
    extracted = {}
    for relative, expected in sorted(files.items()):
        member = Path(relative)
        # anchor (not is_absolute) also catches rooted-but-drive-less paths such as
        # "/etc/passwd" on Windows, where Path.is_absolute() is False.
        if member.anchor or ".." in member.parts:
            return None, "published metadata lists an unsafe path %r" % relative
        path = (package_root / member).resolve()
        if not path.is_relative_to(package_root.resolve()):
            return None, "published metadata path %r escapes the package" % relative
        if not path.is_file():
            return None, "published artifact is missing %s" % relative
        if _sha256_file(path) != expected:
            return None, ("published member %s does not match its manifest digest "
                          "(tampered package)" % relative)
        extracted[relative] = path
    core_dirs = {path.parent for relative, path in extracted.items()
                 if Path(relative).name.startswith("libkylin_")}
    if len(core_dirs) != 1:
        return None, ("published artifact has %d native core directories, expected one"
                      % len(core_dirs))
    return {
        "root": str(package_root),
        "lib_dir": str(core_dirs.pop()),
        "archive": str(archive),
        "sha256": actual,
        "version": str(meta.get("version")),
        "platforms": [str(item) for item in meta.get("platforms") or []],
        "files": files,
    }, None


def _published_core_matches(raw, published):
    """True when a capture that stamps a core stamps one from the manifest.

    C15's primary evidence is the run binding — the sample's only lib dir is the
    unpacked, verified tree. This check strengthens it for the wrappers that
    report `artifact.core` / `artifact.sha256` (the digest of the library they
    loaded): a capture produced against `build/.../stage` can then never be
    relabelled as published, and a stale package fails. Wrappers that do not
    stamp a digest (node, rust) are not penalised — their evidence is the run
    binding above plus a passing C01.
    """
    artifact = raw.get("artifact") or {}
    name = str(artifact.get("core") or "")
    digest = str(artifact.get("sha256") or "").lower()
    if not name or not _HEX64.match(digest):
        return False, "the capture reports no core identity (artifact.core/sha256)"
    entries = [value for relative, value in published["files"].items()
               if Path(relative).name == name]
    if not entries:
        return False, ("the capture loaded %r, which the published manifest does "
                       "not list" % name)
    if digest not in entries:
        return False, ("the capture's %s sha256 is not the published digest "
                       "(local staged bytes cannot satisfy C15)" % name)
    return True, ""


# Same anchored shapes and the same "a set, not the first hit" rule as
# `scripts/build.py` (a Homebrew lib dir can hold several runtimes, and a
# neighbouring `onnxruntime-genai-*` is a different package). Two small copies
# rather than a cross-tree import: this harness runs from any cwd, stdlib only.
_ORT_DIR_VERSION = re.compile(
    r"onnxruntime-(?:osx|win|linux|android|ios|ohos)[^/\\]*?-(\d+\.\d+\.\d+)")
_ORT_LIB_VERSION = re.compile(
    r"libonnxruntime\.(?:so\.)?(\d+\.\d+\.\d+)(?:\.(?:dylib|so))?")


def _observed_runtime_versions(directories):
    """Every inference-runtime version visible on the loader path (ordered)."""
    versions = []
    for directory in directories:
        if not directory:
            continue
        root = Path(directory)
        names = [root.name] + [parent.name for parent in list(root.parents)[:3]]
        try:
            names += [entry.name for entry in sorted(root.iterdir())]
        except OSError:
            pass
        for name in names:
            for pattern in (_ORT_DIR_VERSION, _ORT_LIB_VERSION):
                match = pattern.fullmatch(name)
                if match:
                    if match.group(1) not in versions:
                        versions.append(match.group(1))
    return versions


def _observed_runtime_version(raw, directories, expected=None):
    """TODO-011: the inference runtime version this run can actually prove.

    A device capture may stamp `runtime.ort.version` (the `ort` level leaves
    `runtime` free for a wrapper's own runtime block — the node sample already
    uses it); otherwise the version is read from the ONNX Runtime install the
    gate put on the loader path. A version that is not visible yields None: it
    is not evidence of a mismatch, and guessing one would be worse.
    """
    declared = (raw.get("runtime") or {}).get("ort") or {}
    version = str(declared.get("version") or "").strip()
    if version:
        return version, "capture"
    versions = _observed_runtime_versions(directories)
    if not versions:
        return None, ""
    return (expected if expected in versions else versions[0]), "loader path"


def _mobile_surface_result(raw, c01_status, device_capture, expect_core_sha256):
    """C16 — a REAL device capture, not a hand-written surface declaration.

    A capture only proves a binding on the device when it (a) was pulled off the
    device (`--report`, never a host-run sample), (b) declares a pinned mobile
    surface, and (c) loaded the core (C01). When this run also pinned the staged
    core (a dynamically loaded surface) the capture must stamp exactly that
    core; a capture with another core's digest, or with no identity, fails. A
    statically linked surface (iOS) has no runtime core to hash on the device,
    so it cannot be told apart from a hand-written capture and stays `na`.
    """
    surface = (raw.get("lang"), str(raw.get("platform", "")))
    detail = {"lang": surface[0], "platform": surface[1]}
    if surface not in cases.MOBILE_SURFACES:
        return "na", ("capture is %s/%s — not a declared mobile surface" % surface), detail
    if not device_capture:
        return "na", ("a host-run sample is not a device capture — C16 needs the "
                      "capture pulled off the device"), detail
    if c01_status != "pass":
        state = "missing from the capture" if c01_status is None else "status %r" % c01_status
        return "fail", ("declared mobile surface %s/%s, but C01 (load) is %s"
                        % (surface[0], surface[1], state)), detail
    if not expect_core_sha256:
        # Fail closed: with no core digest to pin (a statically linked surface)
        # the harness cannot tell a real device capture from a hand-written one,
        # so it must not claim the case passed.
        return "na", ("static-link surface: no runtime core digest to pin, so the "
                      "capture cannot be distinguished from a synthesized one"), detail
    artifact = raw.get("artifact") or {}
    digest = str(artifact.get("sha256") or "").lower()
    if not artifact.get("core") or not _HEX64.match(digest):
        return "fail", ("capture carries no core identity (artifact.core/sha256) "
                        "— a synthesized capture cannot satisfy C16"), detail
    if digest != expect_core_sha256.lower():
        return "fail", ("the capture loaded a core with sha256 %s, but this run "
                        "staged %s — the capture is not from this device run"
                        % (digest, expect_core_sha256.lower())), detail
    return "pass", "", detail


# C19 probe driver (TODO-003): one Python run produces every observation; the
# harness asserts on the JSON verdict. It loads the four staged libraries the
# way a consumer would and asserts the contract frozen in
# `core/local/common/include/kylin_abi.h`: the export set, the ABI major
# version, the error set/reset round trip, and the NULL-handle semantics.
_ABI_PROBE_DRIVER = r"""
import ctypes
import json
import sys
from pathlib import Path

MODULES = {
    "kylin_cls": (
        ["kylin_cls_create", "kylin_cls_classify", "kylin_cls_destroy",
         "kylin_cls_last_error_message", "kylin_cls_abi_version",
         "kylin_cls_reset_last_error"],
        1,  # create() path arguments
    ),
    "kylin_det": (
        ["kylin_det_create", "kylin_det_detect", "kylin_det_destroy",
         "kylin_det_last_error_message", "kylin_det_abi_version",
         "kylin_det_reset_last_error"],
        1,
    ),
    "kylin_rec": (
        ["kylin_rec_create", "kylin_rec_recognize", "kylin_rec_destroy",
         "kylin_rec_last_error_message", "kylin_rec_abi_version",
         "kylin_rec_reset_last_error"],
        2,
    ),
    "kylin_ocr": (
        ["kylin_ocr_create", "kylin_ocr_recognize", "kylin_ocr_destroy",
         "kylin_ocr_last_error_message", "kylin_image_rotate180",
         "kylin_ocr_abi_version", "kylin_ocr_reset_last_error"],
        3,
    ),
}

# The frozen contract: every module reports this ABI major (kylin_abi.h).
EXPECTED_ABI_MAJOR = 1


def file_name(module):
    if sys.platform == "win32":
        return module + ".dll"
    if sys.platform == "darwin":
        return "lib" + module + ".dylib"
    return "lib" + module + ".so"


def fail(reason):
    print(json.dumps({"ok": False, "reason": reason}))
    sys.exit(1)


def main():
    lib_dir = Path(sys.argv[1])
    observations = {"symbols": 0, "abiVersions": {}, "reset": {},
                    "nullOperate": {}, "nullMessages": {}}
    libs = {}
    for module, (symbols, _create_paths) in MODULES.items():
        path = lib_dir / file_name(module)
        try:
            lib = ctypes.CDLL(str(path))
        except OSError as error:
            fail("cannot load %s: %s" % (path.name, error))
        for symbol in symbols:
            try:
                getattr(lib, symbol)
            except AttributeError:
                fail("missing symbol %s in %s" % (symbol, module))
            observations["symbols"] += 1
        libs[module] = lib

    # ABI major — the fixed golden expectation.
    for module, lib in libs.items():
        version_fn = getattr(lib, module + "_abi_version")
        version_fn.restype = ctypes.c_int
        version = version_fn()
        observations["abiVersions"][module] = version
        if version != EXPECTED_ABI_MAJOR:
            fail("%s_abi_version() returned %d, expected %d"
                 % (module, version, EXPECTED_ABI_MAJOR))

    # Error set / reset round trip: force a real error offline (a NULL model
    # path), observe it, clear it, observe the empty string. Per module, so a
    # broken reset in one library cannot hide behind another's.
    create_arities = {name: spec[1] for name, spec in MODULES.items()}
    for module, lib in libs.items():
        reset_fn = getattr(lib, module + "_reset_last_error")
        reset_fn.argtypes = []
        reset_fn.restype = None
        error_fn = getattr(lib, module + "_last_error_message")
        error_fn.restype = ctypes.c_char_p
        error_fn.argtypes = []
        reset_fn()
        before = error_fn()
        create_fn = getattr(lib, module + "_create")
        create_fn.restype = ctypes.c_void_p
        create_fn.argtypes = [ctypes.c_char_p] * create_arities[module]
        handle = create_fn(*([None] * create_arities[module]))
        after_create = error_fn()
        reset_fn()
        after_reset = error_fn()
        observations["reset"][module] = {
            "beforeEmpty": before == b"",
            "createRefused": handle in (None, 0),
            "afterCreateNonEmpty": bool(after_create),
            "afterResetEmpty": after_reset == b"",
        }
        if handle not in (None, 0):
            destroy_fn = getattr(lib, module + "_destroy")
            destroy_fn.argtypes = [ctypes.c_void_p]
            destroy_fn(handle)
        if not observations["reset"][module]["afterCreateNonEmpty"]:
            fail("%s: a NULL-path create set no last error" % module)
        if not observations["reset"][module]["afterResetEmpty"]:
            fail("%s: reset_last_error() did not clear the last error" % module)

    # NULL-handle operate calls must be refused with a message, never crash.
    def bind(lib, name, restype, argtypes):
        fn = getattr(lib, name)
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    cls_classify = bind(libs["kylin_cls"], "kylin_cls_classify", ctypes.c_int,
                        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int])
    det_detect = bind(libs["kylin_det"], "kylin_det_detect", ctypes.c_int,
                      [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                       ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    rec_recognize = bind(libs["kylin_rec"], "kylin_rec_recognize", ctypes.c_int,
                         [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                          ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    ocr_recognize = bind(libs["kylin_ocr"], "kylin_ocr_recognize", ctypes.c_int,
                         [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                          ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    probes = (
        ("kylin_cls", cls_classify(None, None, 0, 0)),
        ("kylin_det", det_detect(None, None, 0, 0, None, 0, None)),
        ("kylin_rec", rec_recognize(None, None, 0, 0, None, 0, None)),
        ("kylin_ocr", ocr_recognize(None, None, 0, 0, None, 0, None)),
    )
    for module, return_code in probes:
        observations["nullOperate"][module] = return_code
        message = getattr(libs[module], module + "_last_error_message")()
        observations["nullMessages"][module] = bool(message)
        if return_code != -1:
            fail("%s: operate with a NULL handle returned %d, expected -1"
                 % (module, return_code))
        if not observations["nullMessages"][module]:
            fail("%s: operate with a NULL handle set no last error" % module)

    # destroy(NULL) is a safe no-op on every module.
    for module, lib in libs.items():
        destroy_fn = bind(lib, module + "_destroy", None, [ctypes.c_void_p])
        destroy_fn(None)
    observations["destroyNull"] = True

    # rotate180 with invalid arguments is the documented silent no-op.
    rotate_fn = bind(libs["kylin_ocr"], "kylin_image_rotate180", None,
                     [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p])
    rotate_fn(None, 0, 0, None)
    observations["rotateInvalid"] = True

    print(json.dumps({"ok": True, **observations}))


if __name__ == "__main__":
    main()
"""


def _native_core_present(lib_dir):
    """True when `lib_dir` holds at least one native core library.

    A js-lite cell passes the WASM directory as `--lib-dir` (`kylin_ocr.js` +
    `kylin_ocr.wasm`) — the C ABI contract that cell does not link cannot be
    probed there, so C19 is not applicable rather than a failure.
    """
    for module in ("kylin_cls", "kylin_det", "kylin_rec", "kylin_ocr"):
        if sys.platform == "win32":
            name = module + ".dll"
        elif sys.platform == "darwin":
            name = "lib" + module + ".dylib"
        else:
            name = "lib" + module + ".so"
        if (Path(lib_dir) / name).is_file():
            return True
    return False


def _probe_abi_contract(lib_dir, loader_dirs):
    """C19 — the frozen C ABI contract, exercised by the harness itself.

    TODO-003's acceptance: the version and error APIs are exercised by the
    shared case set in every language cell, without asking any sample to grow
    ABI-specific code. The probe runs in a subprocess with the same loader
    environment the samples get (a bundled darwin stage resolves through
    @loader_path on its own; other platforms need the loader path) and
    asserts what `core/local/common/include/kylin_abi.h` freezes: the export
    set, the ABI major version, the error set/reset round trip, and the
    NULL-handle semantics.
    """
    command = [sys.executable, "-c", _ABI_PROBE_DRIVER, str(lib_dir)]
    try:
        completed = subprocess.run(command, env=_loader_env(lib_dir, loader_dirs),
                                   check=False, capture_output=True, text=True,
                                   timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, "C19 probe could not run: %s" % error
    try:
        verdict = json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return False, ("C19 probe produced no verdict (exit %d: %s)"
                       % (completed.returncode,
                          (completed.stderr or "").strip()[:200]))
    if verdict.get("ok"):
        return True, "%d symbols, ABI v%d" % (verdict.get("symbols", 0),
                                              verdict.get("abiVersions", {}).get(
                                                  "kylin_ocr", 0))
    return False, verdict.get("reason", "unknown failure")


def _probe_run(args, lib_dir, out_path, loader_lib_dir=None):
    """Run the sample once with `lib_dir`; return (exit code, report, last line).

    `lib_dir` is the value handed to the sample via `--lib-dir`. `loader_lib_dir`
    is what goes on the loader path: the control run needs the REAL stage there
    (otherwise a statically imported core DLL fails at process start and the
    control fails for the wrong reason), while the missing-core probe leaves it
    empty so that "refuses to start" is a genuine observation.
    """
    command = _runner_command(args.sample) + [
        "--fixtures", str(args.fixtures),
        "--models", str(args.models),
        "--lib-dir", str(lib_dir),
        "--out", str(out_path),
        "--threads", "1",
        "--case", "C01",
    ]
    try:
        completed = subprocess.run(command,
                                   env=_loader_env(loader_lib_dir, args.loader_dir),
                                   check=False, capture_output=True, text=True,
                                   timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, None, "probe could not run: %s" % error
    message = (completed.stderr or completed.stdout or "").strip()
    last_line = message.splitlines()[-1][:200] if message else ""
    report = None
    if out_path.is_file():
        try:
            report = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None
    return completed.returncode, report, last_line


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
    parser.add_argument("--sample", default=None,
                        help="path to the language sample executable (the runner)")
    parser.add_argument("--report", default=None, metavar="RAW_JSON",
                        help="grade an already-produced raw capture instead of running "
                             "a sample (mobile jobs: the report is pulled off the device)")
    parser.add_argument("--models", default=None,
                        help="model directory (cls/ det/ rec/ layout)")
    parser.add_argument("--lib-dir", default=None, help="staged core lib directory")
    parser.add_argument("--published", default=None, metavar="ARCHIVE",
                        help="published slice to consume instead of the local stage "
                             "(C15); requires --published-sha256 and "
                             "--published-version, and replaces --lib-dir")
    parser.add_argument("--published-sha256", default=None, metavar="HEX",
                        help="digest the store manifest pins for --published")
    parser.add_argument("--published-version", default=None, metavar="VERSION",
                        help="version the in-package metadata must declare")
    parser.add_argument("--expect-core-sha256", default=None, metavar="HEX",
                        help="digest of the core this run staged for the device; "
                             "C16 fails a capture that stamps another core (TODO-009)")
    parser.add_argument("--loader-dir", action="append", default=[],
                        help="extra runtime directory on the loader path "
                             "(e.g. ONNX Runtime); repeatable")
    parser.add_argument("--expect-runtime-version", default=None, metavar="X.Y.Z",
                        help="inference runtime version this repo pins; C01 fails "
                             "when the capture stamps, or the loader path exposes, "
                             "another version (TODO-011)")
    parser.add_argument("--fixtures", default=str(fixtures.default_fixture_dir()),
                        help="fixture directory (rebuilt from test/core/testfiles/e2e)")
    parser.add_argument("--golden", default=str(HERE / "golden.json"))
    parser.add_argument("--out", required=True, help="report path")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--expect-lang", default=None, metavar="LANG",
                        help="language the runner must declare; the gate then "
                             "enforces that language's case set instead of "
                             "trusting the runner's self-declaration")
    parser.add_argument("--sample-name", default=None, metavar="NAME",
                        help="matrix cell name for the report when the runner "
                             "delegates to another sample (TODO-007); the raw "
                             "capture keeps the runner's own declaration")
    parser.add_argument("--compare-with", action="append", default=[],
                        metavar="RAW_JSON",
                        help="another language's raw capture; enables C13 "
                             "(cross-language agreement). Repeatable.")
    parser.add_argument("--strict", action="store_true",
                        help="turn SKIP into FAIL (R-12)")
    parser.add_argument("--update-golden", action="store_true",
                        help="capture golden from this run (first green language)")
    parser.add_argument("--no-prep", action="store_true",
                        help="reuse the existing fixture directory")
    args = parser.parse_args(argv)
    if bool(args.sample) == bool(args.report):
        print("e2e: exactly one of --sample (run a sample) or --report (grade a "
              "capture) is required", file=sys.stderr)
        return EXIT_NO_RUNNER
    # Absolute paths only: Windows ignores relative entries in PATH when it
    # resolves a DLL, which would make a perfectly good stage look unloadable.
    args.sample = str(Path(args.sample).resolve()) if args.sample else None
    args.report = str(Path(args.report).resolve()) if args.report else None
    args.models = str(Path(args.models).resolve()) if args.models else None
    args.lib_dir = str(Path(args.lib_dir).resolve()) if args.lib_dir else None
    args.loader_dir = [str(Path(directory).resolve()) for directory in args.loader_dir]
    args.fixtures = str(Path(args.fixtures).resolve())
    args.out = str(Path(args.out).resolve())
    args.golden = str(Path(args.golden).resolve())
    args.published = str(Path(args.published).resolve()) if args.published else None

    # C15 (plan §6.3): a cell proves ONE path — the downloaded published slice —
    # and never the local stage. The pin and the unpacked root are resolved
    # BEFORE the runner starts, so a tampered/unpinned package can never be
    # graded as a case result.
    args.published_info = None
    if not args.published and (args.published_sha256 or args.published_version):
        print("e2e: --published-sha256/--published-version require --published",
              file=sys.stderr)
        return EXIT_NO_RUNNER
    if args.published and args.report:
        print("e2e: --published runs a sample from the downloaded slice; it cannot "
              "be combined with --report (a capture proves the device path, not "
              "the download)", file=sys.stderr)
        return EXIT_NO_RUNNER
    if args.published:
        info, problem = _resolve_published(args.published, args.published_sha256,
                                           args.published_version)
        if problem:
            print("e2e: %s" % problem, file=sys.stderr)
            return EXIT_FAIL
        if args.lib_dir and not Path(args.lib_dir).resolve().is_relative_to(
                Path(info["root"]).resolve()):
            print("e2e: --lib-dir %s is outside the unpacked published artifact — "
                  "local staged bytes must not satisfy C15" % args.lib_dir,
                  file=sys.stderr)
            return EXIT_FAIL
        args.published_info = info
        args.lib_dir = info["lib_dir"]

    # R-12: a missing runner is detected BEFORE fixture prep so the harness never
    # needs Pillow/numpy on a host where nothing was built (and `--strict` fails
    # for the right reason: no runner, not a missing imaging dependency).
    if args.report:
        # The device produced this capture; there is nothing to build or prepare
        # here. A missing capture is an infrastructure failure, never a grade.
        if not os.path.isfile(args.report):
            print("e2e: no device capture at %s — the mobile sample reported "
                  "nothing to grade" % args.report, file=sys.stderr)
            return EXIT_NO_RUNNER
        try:
            raw = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            print("e2e: device capture %s is unreadable: %s"
                  % (args.report, error), file=sys.stderr)
            return EXIT_NO_RUNNER
    else:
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
    issues.extend(_validate_inventory(raw, args.expect_lang))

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
    peers = []
    for peer_path in args.compare_with:
        try:
            peer_raw = json.loads(Path(peer_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            issues.append("C13 peer report unreadable at %s: %s" % (peer_path, error))
            continue
        peers.append((peer_path, peer_raw))
    results = []
    for case in cases.CASES:
        case_id = case["id"]
        if case_id == "C13":
            # Plan §5.2 C13: cross-language agreement is a pipeline gate, so it is
            # evaluated only when a peer capture is supplied — never assumed green.
            if not peers:
                results.append({
                    "id": case_id, "name": case["name"], "scope": "pipeline",
                    "status": "na",
                    "reason": cases.PIPELINE_REASONS.get(case_id, "no peer report"),
                })
                continue
            problems = _compare_with_peers(raw, peers)
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "pass" if not problems else "fail",
                "reason": "; ".join(problems),
            })
            continue
        if case_id == "C14":
            # Plan §5.2 C14: the probe re-invokes the runner with an empty lib dir.
            # A device capture cannot be re-invoked from here, so the case is
            # reported as not-applicable rather than assumed green.
            if not args.sample:
                results.append({
                    "id": case_id, "name": case["name"], "scope": "pipeline",
                    "status": "na",
                    "reason": "device capture — C14 requires a host-side runner probe",
                })
                continue
            passed, reason, message = _probe_missing_core(args)
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "pass" if passed else "fail",
                "reason": reason if not passed else message,
            })
            continue
        if case_id == "C15":
            # Plan §5.2 C15 / §6.3: packaged consumption is only meaningful
            # against the bytes a user downloads. No published slice -> `na`
            # (the local stage is a different path); a supplied slice has already
            # been verified before the runner started, so this case pins the
            # remaining link: the capture must have LOADED a core file listed in
            # that package.
            if not args.published_info or not args.sample:
                results.append({
                    "id": case_id, "name": case["name"], "scope": "pipeline",
                    "status": "na",
                    "reason": cases.PIPELINE_REASONS.get(case_id, "no published artifact"),
                })
                continue
            published = args.published_info
            problems = []
            # The wrapper's `platform` label is not the store slug (node reports
            # `win32-x64`, the store says `windows-x64`), and the slice was
            # pulled for THIS cell, so the label is not a trustworthy cross-check.
            # What binds the run to the download is that the only lib dir the
            # sample received is inside the verified tree; a sample that also
            # stamps its core must stamp one listed in that tree.
            artifact = raw.get("artifact") or {}
            if _HEX64.match(str(artifact.get("sha256") or "")):
                matched, reason = _published_core_matches(raw, published)
                if not matched:
                    problems.append(reason)
            detail = {"version": published["version"],
                      "sha256": published["sha256"],
                      "platforms": published["platforms"]}
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "pass" if not problems else "fail",
                "detail": detail,
                "reason": "; ".join(problems),
            })
            continue
        if case_id == "C16":
            # Plan §5.2 C16: only a capture pulled off a device may pass, and it
            # must carry the core it loaded. The pairing is pinned by
            # cases.MOBILE_SURFACES so a desktop `dart` run cannot satisfy the
            # mobile surface, and TODO-009's pin ties the stamped core to this
            # run — a synthesized capture fails at one of those gates.
            c01 = next((result for result in results
                        if result["id"] == "C01"), None)
            status, reason, detail = _mobile_surface_result(
                raw, c01["status"] if c01 else None,
                args.report is not None, args.expect_core_sha256)
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": status, "detail": detail, "reason": reason,
            })
            continue
        if case_id == "C19":
            # TODO-003: the frozen C ABI contract is a harness probe, so every
            # language cell exercises it without per-sample code. A device
            # capture cannot host the probe, a lib dir without the native core
            # (a js-lite wasm cell) has nothing to assert, and neither may be a
            # silent pass — all are "not applicable".
            if not args.sample:
                reason, probe = ("device capture — C19 requires a host-side "
                                 "staged core", False)
            elif not args.lib_dir:
                reason, probe = ("no --lib-dir staged core to probe", False)
            elif not _native_core_present(args.lib_dir):
                reason, probe = ("no native core in the lib dir (e.g. a "
                                 "js-lite wasm cell)", False)
            else:
                reason, probe = "", True
            if not probe:
                results.append({
                    "id": case_id, "name": case["name"], "scope": "pipeline",
                    "status": "na",
                    "reason": reason,
                })
                continue
            passed, reason = _probe_abi_contract(args.lib_dir, args.loader_dir)
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "pass" if passed else "fail",
                "reason": reason,
            })
            continue
        if case["scope"] == "pipeline":
            results.append({
                "id": case_id, "name": case["name"], "scope": "pipeline",
                "status": "na",
                "reason": cases.PIPELINE_REASONS.get(case_id, "not applicable in this phase"),
            })
            continue
        raw_case = reported.get(case_id)
        if raw_case is None:
            # Plan §5.2: C09 (lifecycle/leak) is owned by cpp; a wrapper sample
            # is not required to repeat it, so its absence is "not applicable"
            # for that language rather than a failure.
            if case_id not in cases.required_for(raw.get("lang")):
                results.append({"id": case_id, "name": case["name"],
                                "scope": "sample", "status": "na",
                                "reason": "not required for %s samples"
                                          % raw.get("lang")})
                continue
            results.append({"id": case_id, "name": case["name"], "scope": "sample",
                            "status": "fail", "reason": "case not reported by runner"})
            continue
        golden_case = _golden_case(golden, case_id)
        mismatches = _compare_with_golden(raw_case, golden_case)
        # TODO-011: the basic case carries the runtime identity too — a run on
        # another ONNX Runtime than the pinned one fails even when the OCR
        # output happens to match, because the plan's drift risk is exactly the
        # runtime, not the model.
        if case_id == "C01" and args.expect_runtime_version:
            observed, source = _observed_runtime_version(
                raw, args.loader_dir, args.expect_runtime_version)
            if observed and observed != args.expect_runtime_version:
                mismatches.append(
                    "loaded inference runtime %s (%s) but this repo pins %s"
                    % (observed, source, args.expect_runtime_version))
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
        "sample": args.sample_name or raw.get("sample"),
        "language": raw.get("lang"),
        "platform": raw.get("platform"),
        "golden": str(golden_path),
        "cases": results,
        "summary": {"pass": pass_count, "fail": fail_count,
                    "skip": skip_count, "na": na_count},
    }
    if args.published_info:
        # Release evidence: only a run that consumed the verified download
        # carries this block, so a local stage can never be mistaken for it.
        report["published"] = {key: args.published_info[key]
                               for key in ("archive", "sha256", "version")}
    if args.expect_runtime_version:
        # TODO-011 evidence: what the gate pinned and what it could prove.
        observed, source = _observed_runtime_version(
            raw, args.loader_dir, args.expect_runtime_version)
        report["runtime"] = {"expected": args.expect_runtime_version,
                             "observed": observed, "source": source}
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
