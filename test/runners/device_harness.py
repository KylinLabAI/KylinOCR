#!/usr/bin/env python3
"""Device-driven mobile harness for the on-device OCR channels.

The harness drives one driver app per platform, hands it only the selected fixture
set, and always tears the device down — after a successful run and after a failed
one. A run is only `PASS` when a device actually executed every selected case and
returned a non-empty OCR payload. A missing tool, device or driver artifact is
`SKIP-with-reason`, never `PASS`.

Fixture rules (benchmark doc §8):
  * only `.jpg` / `.jpeg` / `.png` are OCR inputs; `.pdf` originals are skipped;
  * an image with a sibling `.txt` label is accuracy-scored; without one it is
    performance-only, exactly as `run_test.py` treats it, and an empty label is
    rejected rather than silently dropped;
  * `.expected.json` is rejected (structured-extraction truth is not OCR truth);
  * fixtures are pushed per run and removed by `cleanup()`; nothing is bundled
    into a shipped app.

Usage:
  python3 test/runners/device_harness.py --transport all --cases benchmark \
      --android-apk /tmp/driver.apk --ios-app /tmp/Driver.app \
      --ohos-hap /tmp/driver.hap --output-dir "$TMPDIR/KylinOCR/device_harness/run1"

  python3 test/runners/device_harness.py --list   # probe only, never installs

Exit status: 0 when no transport FAILed (SKIP allowed), 1 when any FAIL.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

SDK_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TESTFILES = SDK_ROOT / "test" / "core" / "testfiles" / "performance"
CASE_LIST_DIR = SDK_ROOT / "test" / "core" / "case_lists"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
RESULT_FILE = "results.json"
MAX_BUNDLE_BYTES = 64 * 1024 * 1024

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_SKIP = "SKIP"
SYSTEM_DESCRIPTORS = {"system/apple-vision", "system/android-auto"}
LOCALAI_TINY_DESCRIPTOR = "localAi/ppocr-v6-tiny"


class FixtureBundleError(RuntimeError):
    """The fixture set cannot be shipped: missing or unusable ground truth."""


class TransportError(RuntimeError):
    """A device command failed; the harness turns it into a FAIL with a reason."""


@dataclass(frozen=True)
class Fixture:
    name: str
    image: Path
    label: Path | None
    sha256: str
    size_bytes: int


@dataclass
class FixtureBundle:
    fixtures: list[Fixture] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    dataset_version: str | None = None

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.fixtures]

    @property
    def performance_only(self) -> list[str]:
        return [f.name for f in self.fixtures if f.label is None]

    @property
    def total_bytes(self) -> int:
        return sum(f.size_bytes for f in self.fixtures)

    def stage(self, target: Path) -> Path:
        """Copy this bundle into `target`; only images and present labels are copied."""
        target.mkdir(parents=True, exist_ok=True)
        for fixture in self.fixtures:
            shutil.copy2(fixture.image, target / fixture.image.name)
            if fixture.label is not None:
                shutil.copy2(fixture.label, target / fixture.label.name)
        return target


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_image_names(testfiles: Path) -> list[str]:
    return sorted(
        path.stem
        for path in testfiles.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


def _case_list(cases: str, available: list[str]) -> list[str] | None:
    """Expand a case list file. Supports the directives run_test.py defines."""
    if cases in ("ALL", "all"):
        return None
    candidate = CASE_LIST_DIR / f"{cases}.txt"
    if not candidate.is_file():
        raise FixtureBundleError(f"unknown case list {cases!r}: {candidate} not found")
    selected: list[str] = []
    for line in candidate.read_text(encoding="utf-8").splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        if token == "ALL":
            selected.extend(available)
        elif token.startswith("RANDOM"):
            count = int(token.split(":", 1)[1]) if ":" in token else 1
            seed = int(os.environ.get("KYLIN_HARNESS_SEED", "0"))
            selected.extend(random.Random(seed).sample(available, min(count, len(available))))
        else:
            selected.append(token)
    return list(dict.fromkeys(selected))


def scan_fixtures(
    testfiles: Path = DEFAULT_TESTFILES,
    cases: str = "benchmark",
    max_total_bytes: int = MAX_BUNDLE_BYTES,
) -> FixtureBundle:
    """Build the shippable fixture set, failing fast on unusable ground truth."""
    testfiles = Path(testfiles)
    if not testfiles.is_dir():
        raise FixtureBundleError(f"fixture directory not found: {testfiles}")

    manifest = testfiles / "dataset.manifest.json"
    dataset_version: str | None = None
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FixtureBundleError(f"cannot read {manifest.name}: {exc}") from exc
        version = data.get("dataset_version") if isinstance(data, dict) else None
        if not isinstance(version, str) or not version.strip():
            raise FixtureBundleError(f"{manifest.name} has no dataset_version")
        dataset_version = version

    available = _read_image_names(testfiles)
    expected = _case_list(cases, available)
    if expected is None:
        selected = available
    else:
        selected = [name for name in expected if name in available]
        missing = sorted(set(expected) - set(available))
        if missing:
            raise FixtureBundleError(f"case list {cases!r} names missing images: {missing}")

    bundle = FixtureBundle(dataset_version=dataset_version)
    for name in selected:
        image = next(
            (
                testfiles / f"{name}{suffix}"
                for suffix in (".jpg", ".jpeg", ".png")
                if (testfiles / f"{name}{suffix}").is_file()
            ),
            None,
        )
        if image is None:
            raise FixtureBundleError(f"{name}: image disappeared during the scan")
        label = testfiles / f"{name}.txt"
        if label.is_file():
            if not any(line.strip() for line in label.read_text(encoding="utf-8").splitlines()):
                raise FixtureBundleError(f"{name}: label {label.name} is empty")
            label_path: Path | None = label
        else:
            # Mirrors run_test.py: an image without a label is performance-only.
            label_path = None
        bundle.fixtures.append(
            Fixture(
                name=name,
                image=image,
                label=label_path,
                sha256=_sha256(image),
                size_bytes=image.stat().st_size,
            )
        )

    for unexpected in testfiles.rglob("*.expected.json"):
        raise FixtureBundleError(
            f"{unexpected.name}: structured-extraction truth is not an OCR fixture"
        )
    for pdf in sorted(testfiles.glob("*.pdf")):
        bundle.skipped.append({"name": pdf.name, "reason": "pdf originals are not OCR inputs"})
    for other in sorted(testfiles.glob("*.txt")):
        if other.stem not in {f.name for f in bundle.fixtures}:
            bundle.skipped.append(
                {"name": other.name, "reason": "label without a selected image"}
            )

    if bundle.total_bytes > max_total_bytes:
        raise FixtureBundleError(
            f"fixture bundle is {bundle.total_bytes} bytes, over the "
            f"{max_total_bytes}-byte cap"
        )
    if not bundle.fixtures:
        raise FixtureBundleError(f"no fixture images found in {testfiles}")
    return bundle


class CommandRunner:
    """Thin `subprocess.run` wrapper so transports are testable without a device."""

    def __init__(self, exec_fn: Callable[[Sequence[str], int], subprocess.CompletedProcess] | None = None):
        self._exec = exec_fn or self._subprocess

    @staticmethod
    def _subprocess(argv: Sequence[str], timeout: int) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                list(argv), capture_output=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise TransportError(f"{argv[0]} not found: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise TransportError(f"{' '.join(argv)} timed out after {timeout}s") from exc

    def ok(self, argv: Sequence[str], timeout: int = 120) -> str:
        proc = self._exec(argv, timeout)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise TransportError(f"{' '.join(argv)} failed: {detail or proc.returncode}")
        return proc.stdout or ""

    def run(self, argv: Sequence[str], timeout: int = 60) -> subprocess.CompletedProcess:
        """Execute without raising — used where a non-zero exit is data."""
        return self._exec(argv, timeout)

    def probe(self, argv: Sequence[str], timeout: int = 60) -> tuple[bool, str]:
        """Return (reachable, stdout-or-error-detail). Never raises."""
        try:
            proc = self._exec(argv, timeout)
        except Exception as exc:  # noqa: BLE001 - probe must never raise
            return False, str(exc)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            return False, detail or f"exit {proc.returncode}"
        return True, proc.stdout or ""


class Transport:
    """One platform's driver-app lifecycle. Subclasses implement the verbs."""

    name = "abstract"
    descriptor_id: str | None = None

    def __init__(self, commands: CommandRunner):
        self.commands = commands

    def probe(self) -> tuple[bool, str]:
        return False, "transport not configured"

    def install(self) -> None:
        raise NotImplementedError

    def push(self, bundle: FixtureBundle, staging: Path) -> None:
        raise NotImplementedError

    def run_cases(self, bundle: FixtureBundle, timeout_s: int = 900) -> list[dict]:
        raise NotImplementedError

    def cleanup(self) -> None:
        raise NotImplementedError

    def residue(self) -> list[str]:
        return []


def _reject_json_constant(name: str):
    raise ValueError(f"non-finite JSON constant {name} is not a measurement")


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _failed_case(item: dict, reason: str) -> dict:
    failed = dict(item)
    if not _finite_number(failed.get("latency_ms")):
        failed["latency_ms"] = None
    failed["status"] = STATUS_FAIL
    failed["reason"] = reason
    return failed


def _load_case_results(raw: str, bundle: FixtureBundle) -> list[dict]:
    try:
        payload = json.loads(raw, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise TransportError(f"driver output is not JSON: {exc}") from exc
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(cases, list):
        raise TransportError("driver output has no 'cases' list")
    return cases


def _system_metadata_errors(item: dict, fixture: Fixture,
                            descriptor_id: str,
                            expected_dataset_version: str | None) -> list[str]:
    errors: list[str] = []
    if item.get("descriptor_id") != descriptor_id:
        errors.append(f"descriptor_id is not {descriptor_id}")
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        errors.append("missing OCR text")
    latency = item.get("latency_ms")
    if not _finite_number(latency) or latency <= 0:
        errors.append("missing finite positive latency_ms")
    dataset_version = item.get("dataset_version")
    if not isinstance(dataset_version, str) or not dataset_version.strip():
        errors.append("missing dataset_version")
    elif not expected_dataset_version:
        errors.append("no approved dataset_version in the fixture manifest")
    elif dataset_version != expected_dataset_version:
        errors.append(f"dataset_version mismatch: expected {expected_dataset_version}")
    if item.get("fixture_sha256") != fixture.sha256:
        errors.append("fixture_sha256 mismatch")
    return errors


def _localai_metadata_errors(item: dict, fixture: Fixture,
                             descriptor_id: str,
                             expected_dataset_version: str | None) -> list[str]:
    errors: list[str] = []
    if item.get("descriptor_id") != descriptor_id:
        errors.append(f"descriptor_id is not {descriptor_id}")
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        errors.append("missing OCR text")
    latency = item.get("latency_ms")
    if not _finite_number(latency) or latency <= 0:
        errors.append("missing finite positive latency_ms")
    dataset_version = item.get("dataset_version")
    if not isinstance(dataset_version, str) or not dataset_version.strip():
        errors.append("missing dataset_version")
    elif not expected_dataset_version:
        errors.append("no approved dataset_version in the fixture manifest")
    elif dataset_version != expected_dataset_version:
        errors.append(f"dataset_version mismatch: expected {expected_dataset_version}")
    if item.get("fixture_sha256") != fixture.sha256:
        errors.append("fixture_sha256 mismatch")
    return errors


def evaluate_cases(results: Iterable[dict], bundle: FixtureBundle,
                   descriptor_id: str | None = None) -> tuple[list[dict], list[str]]:
    """Normalise driver output; PASS requires a real, non-empty OCR payload."""
    by_name = {str(item.get("case")): item for item in results if isinstance(item, dict)}
    normalised: list[dict] = []
    failures: list[str] = []
    for fixture in bundle.fixtures:
        item = by_name.get(fixture.name)
        if item is None:
            failures.append(f"{fixture.name}: no result returned")
            normalised.append({"case": fixture.name, "status": STATUS_FAIL,
                               "reason": "no result returned"})
            continue
        status = str(item.get("status", "")).upper()
        blocks = item.get("blocks")
        reason = item.get("reason")
        if status != STATUS_PASS:
            detail = reason or f"driver reported {status or 'no status'}"
            failures.append(f"{fixture.name}: {detail}")
            normalised.append(_failed_case(item, detail))
            continue
        if isinstance(blocks, bool) or not isinstance(blocks, int) or blocks <= 0:
            failures.append(f"{fixture.name}: PASS without OCR blocks")
            normalised.append(_failed_case(item, "PASS without OCR blocks"))
            continue
        if descriptor_id in SYSTEM_DESCRIPTORS:
            errors = _system_metadata_errors(
                item, fixture, descriptor_id, bundle.dataset_version)
            if errors:
                detail = "; ".join(errors)
                failures.append(f"{fixture.name}: {detail}")
                normalised.append(_failed_case(item, detail))
                continue
        if descriptor_id == LOCALAI_TINY_DESCRIPTOR:
            errors = _localai_metadata_errors(
                item, fixture, descriptor_id, bundle.dataset_version)
            if errors:
                detail = "; ".join(errors)
                failures.append(f"{fixture.name}: {detail}")
                normalised.append(_failed_case(item, detail))
                continue
        normalised.append({**item, "case": fixture.name, "status": STATUS_PASS})
    return normalised, failures


@dataclass
class DeviceResult:
    transport: str
    status: str
    reason: str = ""
    cases: list[dict] = field(default_factory=list)
    residue: list[str] = field(default_factory=list)
    fixture_skips: list[dict] = field(default_factory=list)
    descriptor_id: str | None = None
    dataset_version: str | None = None
    case_failures: bool = False

    def as_dict(self) -> dict:
        return {
            "transport": self.transport,
            "status": self.status,
            "reason": self.reason,
            "cases": self.cases,
            "residue": self.residue,
            "fixture_skips": self.fixture_skips,
            "descriptor_id": self.descriptor_id,
            "dataset_version": self.dataset_version,
            "case_failures": self.case_failures,
        }


def run_transport(
    transport: Transport,
    bundle: FixtureBundle,
    work_dir: Path,
    timeout_s: int = 900,
) -> DeviceResult:
    """Run one transport with an unconditional teardown + residue assertion."""
    available, reason = transport.probe()
    if not available:
        return DeviceResult(
            transport=transport.name,
            status=STATUS_SKIP,
            reason=f"SKIP-with-reason: {reason}",
            fixture_skips=bundle.skipped,
            descriptor_id=transport.descriptor_id,
            dataset_version=bundle.dataset_version,
        )

    result = DeviceResult(
        transport=transport.name,
        status=STATUS_PASS,
        fixture_skips=bundle.skipped,
        descriptor_id=transport.descriptor_id,
        dataset_version=bundle.dataset_version,
    )
    staging = work_dir / f"stage-{transport.name}"
    raw_cases: list[dict] = []
    try:
        # iOS transports mutate the on-disk .app bundle during push (the
        # fixtures ride inside the bundle), so push MUST happen before the
        # install; every other transport installs first and pushes after.
        if getattr(transport, "push_before_install", False):
            transport.push(bundle, staging)
            transport.install()
        else:
            transport.install()
            transport.push(bundle, staging)
        raw_cases = transport.run_cases(bundle, timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a FAIL result
        result.status = STATUS_FAIL
        result.reason = str(exc)
    finally:
        try:
            transport.cleanup()
        except Exception as exc:  # noqa: BLE001 - teardown must not mask the run
            result.residue.append(f"cleanup failed: {exc}")
        try:
            result.residue.extend(transport.residue())
        except Exception as exc:  # noqa: BLE001
            result.residue.append(f"residue check failed: {exc}")
        try:
            if staging.exists():
                shutil.rmtree(staging)
            if staging.exists():
                result.residue.append(f"staging dir survived cleanup: {staging}")
        except Exception as exc:  # noqa: BLE001
            result.residue.append(f"staging cleanup failed: {exc}")

    if result.status == STATUS_PASS:
        normalised, failures = evaluate_cases(raw_cases, bundle, transport.descriptor_id)
        result.cases = normalised
        if failures:
            # Case-level failures fail the run (strict gate), but the per-case
            # measurements stay visible: the store report keeps PASS rows and
            # marks the lane FAIL via the fail count, instead of erasing every
            # measured sample because one unrelated case produced no text.
            result.case_failures = True
            result.status = STATUS_FAIL
            result.reason = "; ".join(failures)
    else:
        result.cases = []

    if result.status == STATUS_PASS and result.residue:
        result.status = STATUS_FAIL
        result.reason = "device residue after teardown: " + "; ".join(result.residue)
    return result


# ---------------------------------------------------------------------------
# Platform transports
# ---------------------------------------------------------------------------

ANDROID_PACKAGE = "tech.kylinlab.kylin.ocr.test"
ANDROID_DEVICE_ROOT = "/data/local/tmp/kylin_ocr_harness"


class AdbTransport(Transport):
    name = "android"
    descriptor_id = LOCALAI_TINY_DESCRIPTOR

    def __init__(self, commands: CommandRunner, apk: Path | None, package: str = ANDROID_PACKAGE):
        super().__init__(commands)
        self.apk = Path(apk) if apk else None
        self.package = package
        self.device_root = ANDROID_DEVICE_ROOT
        self._installed = False
        self._pushed = False

    def probe(self) -> tuple[bool, str]:
        if self.apk is None:
            return False, "no --android-apk driver configured"
        if not self.apk.is_file():
            return False, f"driver apk not found: {self.apk}"
        ok, detail = self.commands.probe(["adb", "devices"])
        if not ok:
            return False, f"adb devices failed: {detail}"
        online = [
            line.split("\t", 1)[0]
            for line in detail.splitlines()
            if "\tdevice" in line
        ]
        if not online:
            return False, "no adb device online"
        return True, ""

    def install(self) -> None:
        self.commands.ok(["adb", "install", "-r", "-t", str(self.apk)], timeout=300)
        self._installed = True

    def push(self, bundle: FixtureBundle, staging: Path) -> None:
        bundle.stage(staging)
        self.commands.ok(["adb", "shell", "rm", "-rf", self.device_root])
        self.commands.ok(["adb", "shell", "mkdir", "-p", self.device_root])
        self.commands.ok(["adb", "push", str(staging), self.device_root], timeout=300)
        self._pushed = True

    def run_cases(self, bundle: FixtureBundle, timeout_s: int = 900) -> list[dict]:
        self.commands.ok(
            [
                "adb", "shell", "am", "instrument", "-w",
                "-e", "cases", ",".join(bundle.names),
                "-e", "input", self.device_root,
                *(
                    []
                    if not self.descriptor_id and not bundle.dataset_version
                    else (
                        (["-e", "descriptor_id", self.descriptor_id]
                         if self.descriptor_id else [])
                        + (["-e", "dataset_version", bundle.dataset_version]
                           if bundle.dataset_version else [])
                    )
                ),
                f"{self.package}/androidx.test.runner.AndroidJUnitRunner",
            ],
            timeout=timeout_s,
        )
        raw = staging_results(self.device_root)
        results_path = Path(tempfile.mkdtemp(prefix="kylin-adb-")) / RESULT_FILE
        try:
            self.commands.ok(["adb", "pull", raw, str(results_path)])
            return _load_case_results(results_path.read_text(encoding="utf-8"), bundle)
        finally:
            shutil.rmtree(results_path.parent, ignore_errors=True)

    def cleanup(self) -> None:
        if self._pushed:
            self.commands.ok(["adb", "shell", "rm", "-rf", self.device_root])
        if self._installed:
            proc = self.commands.run(["adb", "uninstall", self.package], 120)
            self._installed = False
            if proc.returncode != 0 and "Unknown package" not in (proc.stdout or ""):
                raise TransportError(
                    f"adb uninstall {self.package} failed: "
                    f"{(proc.stderr or proc.stdout).strip()}"
                )

    def residue(self) -> list[str]:
        leftovers: list[str] = []
        proc = self.commands.run(["adb", "shell", "ls", self.device_root], 60)
        if proc.returncode == 0 and (proc.stdout or "").strip():
            leftovers.append(f"{self.device_root} still holds files")
        packages = self.commands.run(["adb", "shell", "pm", "list", "packages", self.package], 60)
        if (packages.stdout or "").strip().startswith("package:"):
            leftovers.append(f"package {self.package} still installed")
        return leftovers


def staging_results(root: str) -> str:
    return f"{root}/{RESULT_FILE}"


def _attach_fixtures(app: Path, staged: Path) -> None:
    """Replace `<app>/fixtures` with the staged set (iOS reads its own bundle)."""
    fixtures_dir = app / "fixtures"
    if fixtures_dir.exists():
        shutil.rmtree(fixtures_dir)
    shutil.copytree(staged, fixtures_dir)


def _read_stdout_results(raw: str, bundle: FixtureBundle) -> list[dict]:
    text = raw.strip()
    if not text:
        raise TransportError("driver produced no output")
    # Hypium embeds custom messages in `OHOS_REPORT_STATUS: stream=...`, where
    # JSON double quotes are escaped. Undo that before locating the object.
    payload = text.replace('\\"', '"')
    start = payload.find("{")
    if start < 0:
        raise TransportError("driver output contains no JSON object")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(payload)):
        char = payload[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return _load_case_results(payload[start:index + 1], bundle)
    raise TransportError("driver JSON object is not closed")


class SimctlTransport(Transport):
    name = "ios-sim"
    descriptor_id = LOCALAI_TINY_DESCRIPTOR
    # The .app bundle must carry the staged fixtures BEFORE install (the
    # host mutates the on-disk bundle during push; the OHOS/Android
    # transports install first and push after).
    push_before_install = True

    def __init__(self, commands: CommandRunner, app: Path | None, udid: str | None,
                 bundle_id: str):
        super().__init__(commands)
        self.app = Path(app) if app else None
        self.udid = udid
        self.bundle_id = bundle_id
        self._installed = False
        self._backup: Path | None = None
        self._fixtures_attached = False

    def probe(self) -> tuple[bool, str]:
        if self.app is None or not self.app.is_dir():
            return False, "no --ios-app driver bundle configured"
        if not self.udid:
            return False, "no --ios-sim-udid configured"
        ok, detail = self.commands.probe(["xcrun", "simctl", "list", "devices"])
        if not ok:
            return False, f"simctl unavailable: {detail}"
        if self.udid not in detail:
            return False, f"simulator {self.udid} not found"
        return True, ""

    def install(self) -> None:
        self.commands.ok(["xcrun", "simctl", "install", self.udid, str(self.app)], timeout=300)
        self._installed = True

    def push(self, bundle: FixtureBundle, staging: Path) -> None:
        bundle.stage(staging)
        fixtures_dir = self.app / "fixtures"
        if fixtures_dir.exists():
            self._backup = staging.parent / "app-fixtures-backup"
            shutil.copytree(fixtures_dir, self._backup)
        _attach_fixtures(self.app, staging)
        self._fixtures_attached = True

    def run_cases(self, bundle: FixtureBundle, timeout_s: int = 900) -> list[dict]:
        container = self.commands.ok(
            ["xcrun", "simctl", "get_app_container", self.udid, self.bundle_id, "data"]
        ).strip()
        results_path = Path(container) / "Documents" / RESULT_FILE
        if results_path.exists():
            results_path.unlink()
        self.commands.ok(
            ["xcrun", "simctl", "launch", "--console", self.udid, self.bundle_id,
             "-descriptor_id", self.descriptor_id or "",
             "-dataset_version", bundle.dataset_version or ""],
            timeout=timeout_s,
        )
        if not results_path.is_file():
            raise TransportError(f"driver did not write {results_path}")
        return _load_case_results(results_path.read_text(encoding="utf-8"), bundle)

    def cleanup(self) -> None:
        fixtures_dir = None if self.app is None else self.app / "fixtures"
        if fixtures_dir is not None:
            if fixtures_dir.exists():
                shutil.rmtree(fixtures_dir)
            if self._backup is not None and self._backup.exists():
                shutil.copytree(self._backup, fixtures_dir)
                self._backup = None
            self._fixtures_attached = False
        if self._installed:
            self.commands.run(["xcrun", "simctl", "terminate", self.udid, self.bundle_id], 60)
            self.commands.ok(["xcrun", "simctl", "uninstall", self.udid, self.bundle_id])
            self._installed = False

    def residue(self) -> list[str]:
        leftovers: list[str] = []
        if self._fixtures_attached:
            leftovers.append("fixtures were not removed from the app bundle")
        proc = self.commands.run(
            ["xcrun", "simctl", "get_app_container", self.udid, self.bundle_id, "data"], 60
        )
        if proc.returncode == 0:
            leftovers.append(f"app container still present for {self.bundle_id}")
        return leftovers


class DevicectlTransport(Transport):
    name = "ios-device"
    descriptor_id = LOCALAI_TINY_DESCRIPTOR
    push_before_install = True

    def __init__(self, commands: CommandRunner, app: Path | None, udid: str | None,
                 bundle_id: str):
        super().__init__(commands)
        self.app = Path(app) if app else None
        self.udid = udid
        self.bundle_id = bundle_id
        self._installed = False
        self._backup: Path | None = None
        self._fixtures_attached = False

    def probe(self) -> tuple[bool, str]:
        if self.app is None or not self.app.is_dir():
            return False, "no --ios-app driver bundle configured"
        if not self.udid:
            return False, "no --ios-device-udid configured"
        ok, detail = self.commands.probe(["xcrun", "devicectl", "list", "devices"])
        if not ok:
            return False, f"devicectl unavailable: {detail}"
        if self.udid not in detail:
            return False, f"device {self.udid} not found"
        return True, ""

    def install(self) -> None:
        self.commands.ok(
            ["xcrun", "devicectl", "device", "install", "app",
             "--device", self.udid, str(self.app)],
            timeout=300,
        )
        self._installed = True

    def push(self, bundle: FixtureBundle, staging: Path) -> None:
        # Physical iOS apps read the fixtures shipped inside their bundle: the
        # host mutates the .app folder before install, so no remote copy verb is
        # needed (and none is invented).
        bundle.stage(staging)
        fixtures_dir = self.app / "fixtures"
        if fixtures_dir.exists():
            self._backup = staging.parent / "app-fixtures-backup"
            shutil.copytree(fixtures_dir, self._backup)
        _attach_fixtures(self.app, staging)
        self._fixtures_attached = True

    def run_cases(self, bundle: FixtureBundle, timeout_s: int = 900) -> list[dict]:
        raw = self.commands.ok(
            ["xcrun", "devicectl", "device", "process", "launch",
             "--device", self.udid, "--console", self.bundle_id,
             "-descriptor_id", self.descriptor_id or "",
             "-dataset_version", bundle.dataset_version or ""],
            timeout=timeout_s,
        )
        return _read_stdout_results(raw, bundle)

    def cleanup(self) -> None:
        fixtures_dir = None if self.app is None else self.app / "fixtures"
        if fixtures_dir is not None:
            if fixtures_dir.exists():
                shutil.rmtree(fixtures_dir)
            if self._backup is not None and self._backup.exists():
                shutil.copytree(self._backup, fixtures_dir)
                self._backup = None
            self._fixtures_attached = False
        if self._installed:
            self.commands.ok(
                ["xcrun", "devicectl", "device", "uninstall", "app",
                 "--device", self.udid, self.bundle_id],
                timeout=120,
            )
            self._installed = False

    def residue(self) -> list[str]:
        leftovers: list[str] = []
        if self._fixtures_attached:
            leftovers.append("fixtures were not removed from the app bundle")
        proc = self.commands.run(
            ["xcrun", "devicectl", "device", "info", "apps", "--device", self.udid], 120
        )
        if proc.returncode == 0 and self.bundle_id in (proc.stdout or ""):
            leftovers.append(f"app {self.bundle_id} still installed")
        return leftovers


OHOS_DEVICE_ROOT = "/data/local/tmp/kylin_ocr_harness"
OHOS_APP_FILES = "data/storage/el2/base/haps/entry/files"
OHOS_APP_FILES_ABS = f"/{OHOS_APP_FILES}"


class HdcTransport(Transport):
    name = "ohos"
    descriptor_id = "system/ohos-core-vision"

    def __init__(self, commands: CommandRunner, hap: Path | None, bundle_name: str,
                 base_hap: Path | None = None,
                 unittest_name: str = "OpenHarmonyTestRunner",
                 module_name: str = "entry_test"):
        super().__init__(commands)
        self.hap = Path(hap) if hap else None
        self.base_hap = Path(base_hap) if base_hap else None
        self.bundle_name = bundle_name
        self.unittest_name = unittest_name
        self.module_name = module_name
        self.device_root = OHOS_DEVICE_ROOT
        self._installed = False
        self._pushed = False

    def probe(self) -> tuple[bool, str]:
        if self.hap is None:
            return False, "no --ohos-hap driver configured"
        if not self.hap.is_file():
            return False, f"driver hap not found: {self.hap}"
        ok, detail = self.commands.probe(["hdc", "list", "targets"])
        if not ok:
            return False, f"hdc list targets failed: {detail}"
        if not [line for line in detail.splitlines() if line.strip()]:
            return False, "no ohos device connected"
        return True, ""

    def install(self) -> None:
        if self.base_hap is not None:
            self.commands.ok(["hdc", "install", "-r", str(self.base_hap)], timeout=600)
        self.commands.ok(["hdc", "install", str(self.hap)], timeout=600)
        self._installed = True

    def push(self, bundle: FixtureBundle, staging: Path) -> None:
        bundle.stage(staging)
        # The App files directory is created on first launch; Hypium's own
        # ability may not create it before fixtures are pushed.
        self.commands.run(["hdc", "shell", "aa", "start", "-b", self.bundle_name,
                           "-a", "EntryAbility"], 120)
        time.sleep(3)
        for source in sorted(staging.iterdir()):
            if source.is_file():
                remote = f"{OHOS_APP_FILES}/{source.name}"
                self.commands.ok(
                    ["hdc", "file", "send", "-b", self.bundle_name, str(source), remote],
                    timeout=120,
                )
        self._pushed = True

    def run_cases(self, bundle: FixtureBundle, timeout_s: int = 900) -> list[dict]:
        raw = self.commands.ok(
            ["hdc", "shell", "aa", "test",
             "-b", self.bundle_name,
             "-m", self.module_name,
             "-s", "unittest", self.unittest_name,
             "-s", "timeout", "600000",
             "-w", "300",
             "-s", "cases", ",".join(bundle.names),
             "-s", "input", OHOS_APP_FILES_ABS],
            timeout=timeout_s,
        )
        return _read_stdout_results(raw, bundle)

    def cleanup(self) -> None:
        if self._pushed:
            self.commands.run(["hdc", "shell", "rm", "-rf", self.device_root], 60)
            self._pushed = False
        if self._installed:
            self.commands.run(["hdc", "uninstall", self.bundle_name], 120)
            self._installed = False

    def residue(self) -> list[str]:
        leftovers: list[str] = []
        proc = self.commands.run(["hdc", "shell", "ls", self.device_root], 60)
        listing = (proc.stdout or "").strip()
        if (proc.returncode == 0 and listing
                and "No such file or directory" not in listing
                and "cannot access" not in listing.lower()):
            leftovers.append(f"{self.device_root} still holds files")
        installed = self.commands.run(["hdc", "shell", "bm", "dump", "-n", self.bundle_name], 60)
        if installed.returncode == 0 and self.bundle_name in (installed.stdout or ""):
            leftovers.append(f"bundle {self.bundle_name} still installed")
        return leftovers


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _run_id() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}"


def _default_output_dir() -> Path:
    return Path(tempfile.gettempdir()) / "KylinOCR" / "device_harness" / _run_id()


def build_transports(args: argparse.Namespace, commands: CommandRunner) -> list[Transport]:
    tokens = list(args.transport)
    if "all" in tokens:
        tokens = ["android", "ios-sim", "ios-device", "ohos"]
    transports: list[Transport] = []
    for token in dict.fromkeys(tokens):
        if token == "android":
            transports.append(AdbTransport(commands, args.android_apk))
        elif token == "ios-sim":
            transports.append(SimctlTransport(commands, args.ios_app, args.ios_sim_udid,
                                              args.ios_bundle_id))
        elif token == "ios-device":
            transports.append(DevicectlTransport(commands, args.ios_app, args.ios_device_udid,
                                                args.ios_bundle_id))
        elif token == "ohos":
            transports.append(HdcTransport(
                commands, args.ohos_hap, args.ohos_bundle,
                base_hap=args.ohos_base_hap,
                unittest_name=args.ohos_unittest,
                module_name=args.ohos_module))
        else:
            raise SystemExit(f"unknown transport {token!r}")
    descriptor_id = getattr(args, "descriptor_id", None)
    if descriptor_id and descriptor_id not in SYSTEM_DESCRIPTORS:
        choices = ", ".join(sorted(SYSTEM_DESCRIPTORS))
        raise SystemExit(f"--descriptor-id must be one of: {choices}")
    if descriptor_id:
        for transport in transports:
            if transport.name == "ohos" and descriptor_id != transport.descriptor_id:
                raise SystemExit(
                    f"--descriptor-id cannot override ohos descriptor {transport.descriptor_id}")
            transport.descriptor_id = descriptor_id
    return transports


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", action="append",
                        choices=["all", "android", "ios-sim", "ios-device", "ohos"],
                        default=None, help="repeatable; default: all")
    parser.add_argument("--cases", default="benchmark",
                        help="benchmark | regression | ALL | a case-list name")
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_TESTFILES)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--timeout", type=int, default=900, help="per-transport seconds")
    parser.add_argument("--descriptor-id", default=None,
                        help="descriptor id for this mobile system round")
    parser.add_argument("--list", action="store_true", help="probe transports only")
    parser.add_argument("--android-apk", type=Path)
    parser.add_argument("--ios-app", type=Path)
    parser.add_argument("--ios-sim-udid")
    parser.add_argument("--ios-device-udid")
    parser.add_argument("--ios-bundle-id", default="tech.kylinlab.kylin.ocr.test")
    parser.add_argument("--ohos-hap", type=Path)
    parser.add_argument("--ohos-base-hap", type=Path,
                        help="optional app HAP installed before the test HAP")
    parser.add_argument("--ohos-bundle", default="tech.kylinlab.kylin.ocr.test")
    parser.add_argument("--ohos-unittest", default="OpenHarmonyTestRunner")
    parser.add_argument("--ohos-module", default="entry_test")
    args = parser.parse_args(argv)

    if args.transport is None:
        args.transport = ["all"]

    try:
        bundle = scan_fixtures(args.fixtures, cases=args.cases)
    except FixtureBundleError as exc:
        print(f"fixture error: {exc}", file=sys.stderr)
        return 1

    transports = build_transports(args, CommandRunner())
    if args.list:
        for transport in transports:
            ok, reason = transport.probe()
            state = "ready" if ok else f"SKIP-with-reason: {reason}"
            print(f"{transport.name}: {state}")
        return 0

    output_dir = args.output_dir or _default_output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)

    results: list[DeviceResult] = []
    try:
        for transport in transports:
            work_dir = Path(tempfile.mkdtemp(prefix=f"kylin-{transport.name}-",
                                             dir=output_dir))
            result: DeviceResult | None = None
            try:
                result = run_transport(transport, bundle, work_dir, timeout_s=args.timeout)
            except Exception as exc:  # noqa: BLE001 - probe failures must not abort the run
                result = DeviceResult(transport=transport.name, status=STATUS_FAIL,
                                      reason=f"harness error: {exc}",
                                      descriptor_id=transport.descriptor_id)
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
                if work_dir.exists() and result is not None:
                    result.residue.append(f"local work dir survived cleanup: {work_dir}")
            results.append(result)
            (output_dir / f"{transport.name}.json").write_text(
                json.dumps(result.as_dict(), indent=2, ensure_ascii=False,
                           allow_nan=False) + "\n",
                encoding="utf-8",
            )
            print(f"{transport.name}: {result.status}"
                  + (f" ({result.reason})" if result.reason else ""))
    finally:
        report = {
            "run_id": output_dir.name,
            "cases": args.cases,
            "dataset_version": bundle.dataset_version,
            "fixtures": [{"name": f.name, "sha256": f.sha256} for f in bundle.fixtures],
            "performance_only": bundle.performance_only,
            "results": [r.as_dict() for r in results],
        }
        (output_dir / "device_harness.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n", encoding="utf-8"
        )

    failed = [r for r in results if r.status == STATUS_FAIL]
    if failed:
        print("FAILED: " + ", ".join(r.transport for r in failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
