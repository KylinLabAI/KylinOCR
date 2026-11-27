#!/usr/bin/env python3
"""Manual per-release OCR performance report (TODO-022).

This runner is deliberately human-triggered. It is never registered in a CI
lane, a merge gate or an automatic release script, and a report is a decision
aid rather than a correctness proof. It uses the generic OCR facade catalog as
its only engine source, runs every executable descriptor on one approved fixture
set, and writes a versioned JSON report plus a human-readable summary.

Usage:
  python3 test/runners/release_performance.py \
      --release VERSION --dataset-manifest MANIFEST_PATH \
      --output OUTPUT_DIR --prior-report PRIOR_JSON \
      [--allow-cloud] [--allow-devices] --confirm-manual [--auto]

With --auto, unset core/toolchain/device pins are derived from the repo VERSION,
the local compiler and the host platform; KYLIN_OCR_LIB_DIR is discovered from
the staged core build or installed wrapper. Add --auto-build to let a missing
facade library trigger `scripts/build.py build` for the host platform. Explicitly
set environment values always win; the report records the resolution source for
every pin so provenance stays auditable.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]

SCHEMA_VERSION = "1.0"
WARMUP_PASSES = 1
MEASURED_PASSES = 5
REGRESSION_P95_RATIO = 0.10
REGRESSION_CER_DELTA = 0.01
REQUIRED_ENV_PINS = ("KYLIN_CORE_VERSION", "KYLIN_TOOLCHAIN")
ORT_LIBDIR_ENV = "KYLIN_OCR_ORT_LIBDIR"
ORT_LIBDIR_ALIAS = "ONNXRUNTIME_LIBDIR"


def _single_sourced_runtime_version() -> str:
    """Read the version that scripts/build.py single-sources for the whole SDK."""
    spec = importlib.util.spec_from_file_location(
        "kylinocr_build_runtime", SDK_ROOT / "scripts" / "build.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.RUNTIME_VERSION


ORT_VERSION = _single_sourced_runtime_version()
ORT_LIBDIR_DEFAULT = (Path.home() / "dev-tools"
                      / f"onnxruntime-win-x64-{ORT_VERSION}" / "lib")


def _host_arch() -> str:
    machine = platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "x64"


def _host_platform_slug() -> str:
    system = platform.system().lower()
    if system == "darwin":
        return "darwin-" + _host_arch()
    if system == "windows":
        return "windows-" + _host_arch()
    if system == "linux":
        return "linux-" + _host_arch()
    return system + "-" + _host_arch()


def _device_pin() -> str:
    return f"host/{platform.system().lower()}/{_host_arch()}"


def _local_toolchain() -> str:
    compiler = os.environ.get("CC", "").strip()
    if not compiler:
        candidates = (("cl", "clang", "gcc") if platform.system().lower() == "windows"
                      else ("clang", "gcc"))
        compiler = next((found for name in candidates
                         if (found := shutil.which(name))), "")
    if not compiler:
        raise ReportError("--auto cannot derive KYLIN_TOOLCHAIN: no compiler on PATH")
    # MSVC's `cl` has no --version flag: it prints a banner even when no input
    # file is given and often exits non-zero, so validate the banner text
    # instead of the return code. Everything else (including a CC override on
    # Windows pointing at clang/gcc) is probed with --version.
    is_msvc = Path(compiler).name.lower() in ("cl", "cl.exe")
    probe = [compiler] if is_msvc else [compiler, "--version"]
    try:
        proc = subprocess.run(probe, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReportError(f"--auto cannot probe the compiler: {exc}") from exc
    if is_msvc:
        # A plain PowerShell may supply cl.exe through CC; its banner then
        # arrives on stderr while stdout only holds the usage line.
        output = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    else:
        output = proc.stdout or proc.stderr
    if is_msvc:
        if "Microsoft (R)" not in output or "Optimizing Compiler" not in output:
            raise ReportError("--auto cannot derive KYLIN_TOOLCHAIN: cl banner not found")
    elif proc.returncode != 0:
        raise ReportError(f"--auto compiler probe exited {proc.returncode}")
    first = output.splitlines()
    if is_msvc:
        line = next((item.strip() for item in first if "Microsoft (R)" in item), "")
    else:
        line = first[0].strip() if first else ""
    if not line:
        raise ReportError("--auto cannot derive KYLIN_TOOLCHAIN: empty compiler output")
    return re.sub(r"\s+", " ", line)[:120]


def _staged_lib_dir() -> Path:
    return (SDK_ROOT / "build" / _host_platform_slug() / "release" / "stage" / "lib")


def _facade_lib_present(lib_dir: Path) -> bool:
    if not lib_dir.is_dir():
        return False
    for path in lib_dir.iterdir():
        name = path.name.lower()
        if ("kylin_ocr_facade" in name
                and name.endswith((".dylib", ".so", ".dll"))):
            return True
    return False


def build_core_for_host(trace_id: str) -> Path:
    """Build and stage the host core when --auto finds no facade library."""
    script = SDK_ROOT / "scripts" / "build.py"
    if not script.is_file():
        raise ReportError(f"--auto cannot build the core: {script} not found")
    cmd = [sys.executable, str(script), "build",
           "--platform", _host_platform_slug(), "--lang", "cpp", "--strict"]
    _log(trace_id, "auto_build_start", command=cmd, cwd=str(SDK_ROOT))
    try:
        proc = subprocess.run(cmd, cwd=str(SDK_ROOT), text=True, timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReportError(f"--auto core build failed: {exc}") from exc
    if proc.returncode != 0:
        raise ReportError(f"--auto core build exited {proc.returncode}")
    lib_dir = _staged_lib_dir()
    if not _facade_lib_present(lib_dir):
        raise ReportError(f"--auto core build produced no facade library in {lib_dir}")
    return lib_dir


def _installed_wrapper_lib_dir() -> Path | None:
    """Locate lib/ next to an importable kylin_ocr wrapper, if one exists."""
    try:
        import kylin_ocr
    except Exception:
        return None
    package_dir = Path(kylin_ocr.__file__).resolve().parent
    for candidate in (package_dir.parent / "lib" / (
            f"{platform.system().lower()}-{_host_arch()}"),
            package_dir / "lib", package_dir):
        if _facade_lib_present(candidate):
            return candidate
    return None


def auto_configure(auto_build: bool = False,
                   trace_id: str | None = None) -> tuple[dict, dict]:
    """Resolve unset pins from repo/host. Returns (env_overrides, sources).

    Does not mutate ``os.environ``: the caller applies the overrides only for
    the duration of the run, so a second call re-derives from the same baseline
    and ``pin_sources`` keeps its audit meaning.
    """
    overrides: dict[str, str] = {}
    sources: dict[str, str] = {}

    def derive(name: str, value_factory, source: str) -> None:
        if os.environ.get(name, "").strip():
            sources[name] = "env"
            return
        overrides[name] = value_factory()
        sources[name] = source

    derive("KYLIN_CORE_VERSION", sdk_version, "repo:VERSION")
    derive("KYLIN_TOOLCHAIN", _local_toolchain, "host:compiler")
    derive("KYLIN_DEVICE", _device_pin, "host:platform")

    lib_dir = os.environ.get("KYLIN_OCR_LIB_DIR", "").strip()
    if lib_dir:
        sources["KYLIN_OCR_LIB_DIR"] = "env"
        if not _facade_lib_present(Path(lib_dir)):
            raise ReportError(f"KYLIN_OCR_LIB_DIR has no facade library: {lib_dir}")
    else:
        staged = _staged_lib_dir()
        installed = None if _facade_lib_present(staged) else _installed_wrapper_lib_dir()
        if _facade_lib_present(staged):
            chosen, source = staged, "auto:staged"
        elif installed is not None:
            chosen, source = installed, "auto:installed"
        elif auto_build:
            chosen, source = build_core_for_host(trace_id or uuid.uuid4().hex), "auto:built"
        else:
            raise ReportError(
                "--auto found no staged facade library; set KYLIN_OCR_LIB_DIR "
                "or pass --auto-build to build the host core")
        overrides["KYLIN_OCR_LIB_DIR"] = str(chosen)
        sources["KYLIN_OCR_LIB_DIR"] = source
    return overrides, sources


_PLATFORM_BITS = {
    "ios": 1 << 0, "macos": 1 << 1, "android": 1 << 2,
    "windows": 1 << 3, "ohos": 1 << 4, "linux": 1 << 5,
}
_MOBILE_BITS = _PLATFORM_BITS["ios"] | _PLATFORM_BITS["android"] | _PLATFORM_BITS["ohos"]
_CLOUD_FLAG = 1 << 0

_SECRET_KEY = re.compile(
    r"(?:^|[_.\-])(token|secret|password|passwd|api[_-]?key|apikey|"
    r"authorization|credential|credentials)(?:[_.\-]|$)",
    re.IGNORECASE)
_SECRET_VALUE = re.compile(
    r"(sk-[A-Za-z0-9]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|Bearer\s+[A-Za-z0-9._-]{12,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|A(?:KIA|SIA)[A-Z0-9]{12,})")


class ReportError(RuntimeError):
    """The release performance report cannot be produced honestly."""


def na(reason: str) -> str:
    """The only spelling of 'not measured': never zero, never guessed."""
    return f"n/a ({reason})"


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def assert_no_secrets(value, path: str = "$") -> None:
    """No credential-looking key or value enters a report (TODO-022 §3/§5)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if item not in (None, "", na("not pinned")) and _SECRET_KEY.search(str(key)):
                raise ReportError(
                    f"refusing to write a credential-looking field: {path}.{key}")
            assert_no_secrets(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            assert_no_secrets(item, f"{path}[{index}]")
    elif isinstance(value, str) and _SECRET_VALUE.search(value):
        raise ReportError(f"refusing to write a credential-looking value at {path}")


def _log(trace_id: str, event: str, **fields) -> None:
    """Structured trace line; only safe identifiers/durations/counts are passed."""
    payload = {
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "level": "INFO", "service": "release-performance", "message": event,
        "trace_id": trace_id, "fields": fields,
    }
    print(json.dumps(payload, sort_keys=True), file=sys.stderr)


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def preload_ort_runtime(trace_id: str | None = None) -> None:
    """Load the pinned ORT DLL before the facade imports it (Windows only).

    ``KYLIN_OCR_ORT_LIBDIR`` is the runner contract; the build-time
    ``ONNXRUNTIME_LIBDIR`` alias is accepted. With neither set, Windows uses the
    canonical pinned ``ORT_VERSION`` install from the dev-tools inventory. POSIX
    keeps its existing behaviour. A set but missing DLL — or a missing pinned
    default — fails closed instead of letting a system library win the race.
    """
    if platform.system().lower() != "windows":
        return
    explicit = os.environ.get(ORT_LIBDIR_ENV, "").strip()
    alias = os.environ.get(ORT_LIBDIR_ALIAS, "").strip()
    if explicit:
        source, libdir = ORT_LIBDIR_ENV, explicit
    elif alias:
        source, libdir = ORT_LIBDIR_ALIAS, alias
    else:
        source, libdir = f"host:default-ort-{ORT_VERSION}", str(ORT_LIBDIR_DEFAULT)
    dll = Path(libdir) / "onnxruntime.dll"
    if not dll.is_file():
        hint = (f" (set {ORT_LIBDIR_ENV})" if source.startswith("host:default")
                else "")
        raise ReportError(f"{source} has no onnxruntime.dll: {libdir}{hint}")
    import ctypes
    directory = str(Path(libdir).resolve())
    try:
        os.add_dll_directory(directory)
        ctypes.WinDLL(str(dll.resolve()))
    except (OSError, AttributeError) as exc:
        raise ReportError(f"cannot preload pinned onnxruntime.dll: {exc}") from exc
    _log(trace_id or uuid.uuid4().hex, "ort_preloaded", env=source,
         directory=directory)


def _percentile(values: list[float], pct: int):
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100.0 * len(ordered)) - 1)
    return round(ordered[index], 3)


def _read_json(path: Path, label: str) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ReportError(f"{label} not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReportError(f"{label} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise ReportError(f"{label} must be a JSON object")
    return data


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_dataset(manifest_path: Path) -> dict:
    """Validate the approved export through the dataset-intake contract."""
    manifest_path = Path(manifest_path)
    intake = _module("kylinocr_dataset_intake", HERE / "dataset_intake.py")
    try:
        dataset = intake.load_dataset(manifest_path, require_approved=True)
    except intake.DatasetError as exc:
        raise ReportError(f"dataset manifest rejected: {exc}") from exc
    approved = dataset.approved_labels()
    if not approved:
        raise ReportError("dataset manifest has no approved labels")
    fixtures = []
    seen = set()
    for label in approved:
        for name in label.page_images:
            image = dataset.root / name
            if not image.is_file():
                raise ReportError(f"approved fixture missing: {image}")
            digest = _sha256_file(image)
            expected = label.page_image_sha256.get(name)
            if digest != expected:
                raise ReportError(f"approved fixture hash mismatch: {name}")
            if name in seen:
                raise ReportError(f"fixture listed twice: {name}")
            seen.add(name)
            fixtures.append({"name": name, "path": str(image), "sha256": digest})
    fixtures.sort(key=lambda item: item["name"])
    fixture_hash = _sha256_text(_canonical(
        [{"name": item["name"], "sha256": item["sha256"]} for item in fixtures]))
    return {
        "path": str(manifest_path),
        "manifest_digest": _sha256_file(manifest_path),
        "dataset_version": dataset.dataset_version,
        "engine_version": dataset.engine_version,
        "source": dataset.source,
        "approval": {"approved": len(approved), "total": len(dataset.labels),
                     "state": "approved"},
        "fixtures": fixtures,
        "fixture_hash": fixture_hash,
    }


def load_catalog(catalog_fn=None) -> list[dict]:
    """Enumerate descriptors from the facade catalog; no static fallback."""
    if catalog_fn is None:
        try:
            from kylin_ocr import facade
        except Exception as exc:
            raise ReportError(
                "facade catalog unavailable; build the core with --lang cpp and "
                f"set KYLIN_OCR_LIB_DIR to the staged library directory: {exc}") from exc
        raw = facade.catalog()
    else:
        raw = catalog_fn()
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ReportError("facade catalog is empty; there is nothing to compare")
    descriptors = []
    for entry in raw:
        if isinstance(entry, dict):
            get = entry.get
        else:
            get = lambda key, default=None, _e=entry: getattr(_e, key, default)
        descriptor_id = str(get("id", "") or "")
        if "/" not in descriptor_id:
            raise ReportError(f"invalid descriptor id: {descriptor_id!r}")
        type_, implementation = descriptor_id.split("/", 1)
        if not type_ or not implementation:
            raise ReportError(f"invalid descriptor id: {descriptor_id!r}")
        caps = get("capabilities", None)
        if caps is not None and not isinstance(caps, dict):
            caps = {key: getattr(caps, key) for key in (
                "has_bbox", "has_confidence", "has_reading_order", "supports_tables",
                "supports_pdf", "has_usage", "max_image_bytes", "max_image_side_px",
                "orientation_modes", "is_offline", "vendor_model_id",
                "language_coverage") if hasattr(caps, key)}
        caps = caps or {}
        descriptors.append({
            "id": descriptor_id,
            "type": type_,
            "implementation": implementation,
            "display_name": str(get("display_name", "") or ""),
            "platforms": int(get("platforms", 0) or 0),
            "available": bool(get("available", 0)),
            "skip_reason": str(get("skip_reason", "") or ""),
            "payload_bytes": int(get("payload_bytes", 0) or 0),
            "capabilities": {key: caps.get(key) for key in (
                "has_bbox", "has_confidence", "has_reading_order", "supports_tables",
                "supports_pdf", "has_usage", "max_image_bytes", "max_image_side_px",
                "orientation_modes", "is_offline", "vendor_model_id",
                "language_coverage")},
        })
    descriptors.sort(key=lambda item: item["id"])
    ids = [item["id"] for item in descriptors]
    if len(set(ids)) != len(ids):
        raise ReportError("facade catalog contains duplicate descriptor ids")
    return descriptors


def host_platform_bit() -> int:
    system = platform.system().lower()
    if system == "darwin":
        return _PLATFORM_BITS["macos"]
    return _PLATFORM_BITS.get(system, _PLATFORM_BITS["linux"])


def descriptor_policy(descriptor: dict, allow_cloud: bool,
                      allow_devices: bool) -> tuple[dict | None, str]:
    """Return (policy, skip_reason). Never substitute another engine."""
    if not descriptor["available"]:
        reason = descriptor["skip_reason"] or "descriptor unavailable"
        if not reason.startswith("SKIP-with-reason:"):
            reason = f"SKIP-with-reason: {reason}"
        return None, reason
    platforms = descriptor["platforms"]
    bit = host_platform_bit()
    if platforms and not (platforms & bit):
        return None, "SKIP-with-reason: descriptor is not registered for this host platform"
    if descriptor["type"] == "cloud" and not allow_cloud:
        return None, "SKIP-with-reason: cloud rows require --allow-cloud (explicit consent)"
    if (descriptor["type"] == "system" and (bit & _MOBILE_BITS)
            and not allow_devices):
        return None, "SKIP-with-reason: device-backed system rows require --allow-devices"
    flags = _CLOUD_FLAG if descriptor["type"] == "cloud" else 0
    return ({"flags": flags, "allow_cloud": bool(allow_cloud),
             "allow_devices": bool(allow_devices), "source": "facade-policy"}, "")


@contextlib.contextmanager
def _applied_env(overrides: dict):
    """Apply derived env pins for one run only; restore afterwards (no global leak)."""
    previous = {name: os.environ.get(name) for name in overrides}
    try:
        for name, value in overrides.items():
            os.environ[name] = value
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def sdk_version() -> str:
    version_file = SDK_ROOT / "VERSION"
    if not version_file.is_file():
        raise ReportError("required pin sdk is missing: VERSION file not found")
    sdk = version_file.read_text(encoding="utf-8").strip()
    if not sdk:
        raise ReportError("required pin sdk is missing: VERSION is empty")
    return sdk


def resolve_pins(dataset: dict, descriptors: list[dict]) -> dict:
    """Resolve every required pin before an engine is created (fail closed)."""
    sdk = sdk_version()
    try:
        proc = subprocess.run(["git", "-C", str(SDK_ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30)
        git_sha = proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        git_sha = ""
    if not git_sha:
        raise ReportError("required pin git_sha is missing: cannot resolve HEAD")
    missing = [name for name in REQUIRED_ENV_PINS if not os.environ.get(name, "").strip()]
    if missing:
        raise ReportError("required pin(s) missing: " + ", ".join(missing))
    os_name = platform.system().lower()
    arch = platform.machine().lower()
    vendors = {}
    for descriptor in descriptors:
        vendor = descriptor["capabilities"].get("vendor_model_id")
        if vendor:
            vendors[descriptor["id"]] = str(vendor)
    staged = {}
    manifest = os.environ.get("KYLIN_RELEASE_MANIFEST", "").strip()
    if manifest:
        raw = _read_json(Path(manifest), "release manifest")
        for key, value in raw.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                staged[str(key)] = int(value)
            elif isinstance(value, dict) and isinstance(value.get("bytes"), int):
                staged[str(key)] = int(value["bytes"])
    return {
        "sdk": sdk,
        "git_sha": git_sha,
        "core": os.environ["KYLIN_CORE_VERSION"].strip(),
        "toolchain": os.environ["KYLIN_TOOLCHAIN"].strip(),
        "device": os.environ.get("KYLIN_DEVICE", "").strip() or _device_pin(),
        "model": dataset["dataset_version"],
        "vendor": vendors,
        "platform": {"os": os_name, "arch": arch},
        "staged_assets": staged,
    }


def load_scores(score_dir: str | None) -> dict:
    """Read `summary.raw` only; a missing descriptor score stays unmeasured."""
    if not score_dir:
        return {}
    root = Path(score_dir)
    if not root.is_dir():
        raise ReportError(f"KYLIN_SCORE_DIR is not a directory: {root}")
    scores = {}
    for path in sorted(root.glob("*.json")):
        data = _read_json(path, f"score {path.name}")
        summary = data.get("summary")
        raw = summary.get("raw") if isinstance(summary, dict) else None
        if not isinstance(raw, dict):
            continue
        stem = path.stem
        if "--" in stem:
            descriptor_id = stem.replace("--", "/", 1)
        else:
            descriptor_id = stem
        scores[descriptor_id] = {
            "raw": dict(raw),
            "usage": data.get("usage") if isinstance(data.get("usage"), dict) else None,
            "cost": data.get("cost") if isinstance(data.get("cost"), dict) else None,
            "source": path.name,
        }
    assert_no_secrets(scores, "scores")
    return scores


def default_engine_factory(descriptor: dict, policy: dict):
    from kylin_ocr import facade
    type_, implementation = descriptor["id"].split("/", 1)
    return facade.create(type_, implementation, facade.Policy(flags=policy["flags"]))


def default_image_loader(path: Path):
    path = Path(path)
    converter = _module("kylinocr_conformance_decode", HERE / "conformance.py")
    if path.suffix.lower() in (".png", ".ppm"):
        return converter.decode_image(path)
    if path.suffix.lower() == ".rgb":
        data = path.read_bytes()
        width = int.from_bytes(data[:4], "little", signed=True)
        height = int.from_bytes(data[4:8], "little", signed=True)
        rgb = data[8:]
        if width <= 0 or height <= 0 or len(rgb) != width * height * 3:
            raise ReportError(f"invalid RGB fixture: {path.name}")
        return rgb, width, height
    try:
        from PIL import Image
    except ImportError as exc:
        raise ReportError(
            f"no stdlib decoder for {path.suffix}; export a PNG/PPM copy: {exc}") from exc
    with Image.open(path) as image:
        rgb_image = image.convert("RGB")
        return rgb_image.tobytes(), rgb_image.width, rgb_image.height


def _windows_peak_rss_bytes() -> int:
    """Process-lifetime peak working set, not POSIX ru_maxrss."""
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    try:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_info = psapi.GetProcessMemoryInfo
        get_info.argtypes = [wintypes.HANDLE,
                             ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        get_info.restype = wintypes.BOOL
        current_process = kernel32.GetCurrentProcess
        current_process.restype = wintypes.HANDLE
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        if not get_info(current_process(), ctypes.byref(counters), counters.cb):
            raise OSError(ctypes.get_last_error() or "GetProcessMemoryInfo failed")
    except (OSError, AttributeError, ValueError) as exc:
        raise ReportError(f"Windows peak-RSS sampler unavailable: {exc}") from exc
    if counters.PeakWorkingSetSize <= 0:
        raise ReportError("Windows peak-RSS sampler returned no measurement")
    return int(counters.PeakWorkingSetSize)


def _peak_rss_bytes() -> int | None:
    if platform.system().lower() == "windows":
        return _windows_peak_rss_bytes()
    try:
        import resource
    except ImportError:
        return None
    value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # Linux reports KiB, macOS reports bytes.
    return value * 1024 if sys.platform.startswith("linux") else value


def measure(engine, fixtures: list[dict], image_loader, trace_id: str) -> dict:
    """Run one warm-up pass and five measured passes over the shared fixtures."""
    images = []
    for fixture in fixtures:
        rgb, width, height = image_loader(Path(fixture["path"]))
        images.append((fixture, rgb, width, height))
    if not images:
        raise ReportError("no fixtures to measure")
    for fixture, rgb, width, height in images:
        engine.recognize(rgb, width, height)
    passes = []
    samples = []
    tokens = 0
    cpu_start = time.process_time()
    rss_reason = ""
    try:
        rss_start = _peak_rss_bytes()
    except ReportError as exc:
        rss_start = None
        rss_reason = str(exc)
    wall_start = time.perf_counter()
    for number in range(1, MEASURED_PASSES + 1):
        pass_samples = []
        for fixture, rgb, width, height in images:
            started = time.perf_counter()
            _, summary = engine.recognize(rgb, width, height)
            elapsed = (time.perf_counter() - started) * 1000.0
            pass_samples.append(round(elapsed, 3))
            samples.append(elapsed)
            usage = getattr(summary, "usage_tokens", 0) or 0
            tokens += int(usage)
        passes.append({"pass": number, "samples_ms": pass_samples})
    wall_seconds = time.perf_counter() - wall_start
    cpu_seconds = time.process_time() - cpu_start
    try:
        rss_end = _peak_rss_bytes()
    except ReportError as exc:
        rss_end = None
        rss_reason = str(exc)
    if rss_start is None or rss_end is None:
        peak_rss = na(rss_reason or
                      "peak resident memory sampler unavailable on this platform")
    else:
        peak_rss = max(rss_start, rss_end)
    _log(trace_id, "measurement_complete", images=len(images),
         passes=MEASURED_PASSES, samples=len(samples))
    return {
        "per_image_ms": [round(value, 3) for value in samples],
        "p50_ms": _percentile(samples, 50),
        "p95_ms": _percentile(samples, 95),
        "throughput_images_per_s": (round(len(samples) / wall_seconds, 3)
                                    if wall_seconds > 0 else na("zero elapsed time")),
        "peak_rss_bytes": peak_rss,
        "cpu_seconds": round(cpu_seconds, 3),
        "usage_tokens": tokens if tokens else None,
        "passes": passes,
    }


def _cer(raw: dict):
    if not isinstance(raw, dict):
        return None
    for key in ("cer", "char_error_rate", "wer", "word_error_rate"):
        value = raw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _prior_descriptors(prior: dict | None) -> dict:
    if not isinstance(prior, dict):
        return {}
    rows = prior.get("descriptors")
    if not isinstance(rows, list):
        return {}
    return {row["id"]: row for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str)}


def compare(current: list[dict], prior_path: Path | None, current_pins: dict,
            fixture_hash: str) -> dict:
    """Classify trends against the prior release; never guess a baseline."""
    rows = []
    prior = None
    if prior_path is not None:
        try:
            prior = _read_json(Path(prior_path), "prior report")
        except ReportError:
            prior = None
    if not isinstance(prior, dict) or prior.get("schema_version") != SCHEMA_VERSION:
        for row in current:
            rows.append({"id": row["id"], "trend": "not comparable",
                         "reason": "no valid prior report; baseline established"})
        return {"prior_release": (prior.get("release") if isinstance(prior, dict)
                                  else na("no valid prior report")),
                "prior_path": str(prior_path) if prior_path else na("no prior report"),
                "rows": rows, "baseline": True}

    prior_pins = prior.get("pins") if isinstance(prior.get("pins"), dict) else {}
    prior_fixture_hash = (prior.get("fixtures") or {}).get("fixture_hash")
    comparable_keys = ("sdk", "core", "model", "vendor", "platform", "device", "toolchain")
    pin_drift = [key for key in comparable_keys
                 if _canonical(prior_pins.get(key)) != _canonical(current_pins.get(key))]
    prior_rows = _prior_descriptors(prior)
    for row in current:
        descriptor_id = row["id"]
        if prior_fixture_hash != fixture_hash:
            reason = "fixture hash differs from prior release"
        elif pin_drift:
            reason = "pin(s) differ from prior release: " + ", ".join(pin_drift)
        elif descriptor_id not in prior_rows:
            reason = "descriptor absent from prior release"
        else:
            reason = ""
        if reason:
            rows.append({"id": descriptor_id, "trend": "not comparable",
                         "reason": reason})
            continue
        before = prior_rows[descriptor_id]
        p95_now = (row.get("latency") or {}).get("p95_ms")
        p95_before = (before.get("latency") or {}).get("p95_ms")
        cer_now = _cer(((row.get("accuracy") or {}).get("raw") or {}))
        cer_before = _cer((((before.get("accuracy") or {}).get("raw")) or {}))
        if not isinstance(p95_now, (int, float)) or not isinstance(p95_before, (int, float)):
            trend, detail = "not comparable", "p95 is not measured in one release"
        elif not isinstance(cer_now, (int, float)) or not isinstance(cer_before, (int, float)):
            trend, detail = "not comparable", "CER is not measured in one release"
        else:
            p95_delta = (p95_before - p95_now) / p95_before if p95_before > 0 else 0.0
            cer_delta = cer_before - cer_now
            p95_regressed = p95_delta < -REGRESSION_P95_RATIO
            cer_regressed = cer_delta < -REGRESSION_CER_DELTA
            p95_improved = p95_delta >= REGRESSION_P95_RATIO
            cer_improved = cer_delta >= REGRESSION_CER_DELTA
            if p95_regressed or cer_regressed:
                trend = "regressed"
            elif p95_improved or cer_improved:
                trend = "improved"
            else:
                trend = "stable"
            detail = f"p95_delta={round(p95_delta, 4)}, cer_delta={round(cer_delta, 4)}"
        rows.append({"id": descriptor_id, "trend": trend, "reason": detail})
    return {"prior_release": prior.get("release", na("prior release not named")),
            "prior_path": str(prior_path), "rows": rows, "baseline": False}


def recommendation(comparison: dict) -> dict:
    regressed = [row["id"] for row in comparison["rows"] if row["trend"] == "regressed"]
    incomparable = [row["id"] for row in comparison["rows"]
                    if row["trend"] == "not comparable"]
    if regressed:
        text = "Further performance work is warranted for: " + ", ".join(regressed)
    elif comparison["baseline"]:
        text = ("Baseline report: no prior comparison is possible; "
                "no performance work can be justified from this run alone")
    else:
        text = "No further performance work is indicated by this report"
    return {"needed": bool(regressed), "text": text,
            "affected_descriptor_ids": regressed,
            "not_comparable_descriptor_ids": incomparable}


def build_report(*, release: str, git_sha: str, generated_at: str, pins: dict,
                 dataset: dict, descriptors: list[dict], allow_cloud: bool,
                 allow_devices: bool, comparison: dict, advice: dict,
                 prior_path: Path | None, pin_sources: dict | None = None) -> dict:
    report = {
        "schema_version": SCHEMA_VERSION,
        "release": release,
        "git_sha": git_sha,
        "generated_at": generated_at,
        "trigger": "local-manual",
        "pins": pins,
        "pin_sources": pin_sources or {},
        "fixtures": {
            "manifest_path": dataset["path"],
            "manifest_digest": dataset["manifest_digest"],
            "fixture_hash": dataset["fixture_hash"],
            "approval": dataset["approval"],
            "dataset_version": dataset["dataset_version"],
            "images": [{"name": item["name"], "sha256": item["sha256"]}
                       for item in dataset["fixtures"]],
        },
        "policy": {"confirm_manual": True, "allow_cloud": bool(allow_cloud),
                   "allow_devices": bool(allow_devices),
                   "warmup_passes": WARMUP_PASSES,
                   "measured_passes": MEASURED_PASSES},
        "descriptors": descriptors,
        "comparison": comparison,
        "recommendation": advice,
        "legend": {
            "PASS": "executed with measurements; no correctness verdict",
            "FAIL": "engine creation or measurement failed; not a measured zero",
            "SKIP": "not executed; no result is implied",
            "n/a": "not measured; the parenthesised reason says why",
            "regressed": "p95 worse by >10% or CER worse by >0.01 absolute",
            "improved": "p95 better by >=10% or CER better by >=0.01, no regression",
            "stable": "neither trend threshold crossed",
            "not comparable": "pins or fixture hash differ; no trend inferred",
            "prior_report": str(prior_path) if prior_path else na("no prior report"),
        },
    }
    assert_no_secrets(report)
    return report


def render_markdown(report: dict) -> str:
    lines = [f"# KylinOCR release performance — `{report['release']}`", ""]
    lines += [f"- Generated: `{report['generated_at']}`",
              f"- Trigger: `{report['trigger']}`",
              f"- git: `{report['git_sha']}`", ""]
    lines += ["## Pins", "", "| Pin | Value |", "|---|---|"]
    for key in ("sdk", "core", "model", "toolchain", "device", "platform"):
        lines.append(f"| {key} | {_canonical(report['pins'].get(key))} |")
    for key in sorted(report["pins"].get("vendor", {})):
        lines.append(f"| vendor.{key} | {report['pins']['vendor'][key]} |")
    fixtures = report["fixtures"]
    lines += ["", "## Fixtures", "",
              f"- Manifest: `{fixtures['manifest_path']}` "
              f"(`{fixtures['manifest_digest']}`)",
              f"- Fixture hash: `{fixtures['fixture_hash']}`",
              f"- Approved: {fixtures['approval']['approved']}/"
              f"{fixtures['approval']['total']}", ""]
    lines += ["## Engines", "",
              "| Descriptor | Type | Status | p50 (ms) | p95 (ms) | Throughput "
              "| Peak RSS | CPU (s) | CER | Tokens | Trend |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    trends = {row["id"]: row for row in report["comparison"]["rows"]}
    for row in report["descriptors"]:
        latency = row.get("latency") or {}
        resource = row.get("resource") or {}
        accuracy = row.get("accuracy") or {}
        raw = accuracy.get("raw") if isinstance(accuracy, dict) else None
        cer = _cer(raw) if isinstance(raw, dict) else None
        usage = row.get("usage") or {}
        trend = trends.get(row["id"], {}).get("trend", "not comparable")
        lines.append(
            f"| {row['id']} | {row['type']} | {row['status']} "
            f"| {latency.get('p50_ms', na('not measured'))} "
            f"| {latency.get('p95_ms', na('not measured'))} "
            f"| {latency.get('throughput_images_per_s', na('not measured'))} "
            f"| {resource.get('peak_rss_bytes', na('not measured'))} "
            f"| {resource.get('cpu_seconds', na('not measured'))} "
            f"| {cer if cer is not None else na('no approved score')} "
            f"| {usage.get('tokens', na('not reported'))} | {trend} |")
    skipped = [row for row in report["descriptors"] if row["status"] == "SKIP"]
    if skipped:
        lines += ["", "## Skipped descriptors", ""]
        for row in skipped:
            lines.append(f"- `{row['id']}`: {row['skip_reason']}")
    failed = [row for row in report["descriptors"] if row["status"] == "FAIL"]
    if failed:
        lines += ["", "## Failed descriptors", ""]
        for row in failed:
            lines.append(f"- `{row['id']}`: {row['error']}")
    advice = report["recommendation"]
    lines += ["", "## Comparison", "",
              f"- Prior release: {report['comparison']['prior_release']}",
              f"- Baseline: {report['comparison']['baseline']}", ""]
    for row in report["comparison"]["rows"]:
        lines.append(f"- `{row['id']}`: {row['trend']} — {row['reason']}")
    lines += ["", "## Recommendation", "", advice["text"], "",
              "## Legend", ""]
    for key in sorted(report["legend"]):
        lines.append(f"- `{key}`: {report['legend'][key]}")
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict, output_dir: Path) -> Path:
    output = Path(output_dir)
    try:
        output.mkdir(parents=True, exist_ok=True)
        markdown = render_markdown(report)
        (output / "release-performance.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8")
        (output / "release-performance.md").write_text(markdown, encoding="utf-8")
    except OSError as exc:
        raise ReportError(f"cannot write the report: {exc}") from exc
    return output


def run(*, release: str, dataset_manifest: Path, output: Path, prior: Path,
        allow_cloud: bool, allow_devices: bool, confirm_manual: bool,
        auto: bool = False, auto_build: bool = False, catalog_fn=None,
        engine_factory=None, image_loader=None, dataset_loader=None,
        generated_at: str | None = None, trace_id: str | None = None) -> dict:
    trace_id = trace_id or uuid.uuid4().hex
    _log(trace_id, "run_start", release=release, confirm_manual=confirm_manual,
         auto=auto, auto_build=auto_build)
    if not confirm_manual:
        raise ReportError("--confirm-manual is mandatory for a release report")
    if auto_build and not auto:
        raise ReportError("--auto-build requires --auto")
    for name, value in (("--release", release),
                        ("--dataset-manifest", str(dataset_manifest)),
                        ("--output", str(output)), ("--prior-report", str(prior))):
        if not value:
            raise ReportError(f"missing required argument: {name}")
    preload_ort_runtime(trace_id)
    overrides, pin_sources = (
        auto_configure(auto_build=auto_build, trace_id=trace_id) if auto else ({}, {}))
    with _applied_env(overrides):
        return _run_with_pins(
            release=release, dataset_manifest=dataset_manifest, output=output,
            prior=prior, allow_cloud=allow_cloud, allow_devices=allow_devices,
            catalog_fn=catalog_fn, engine_factory=engine_factory,
            image_loader=image_loader, dataset_loader=dataset_loader,
            generated_at=generated_at, trace_id=trace_id, pin_sources=pin_sources)


def _run_with_pins(*, release: str, dataset_manifest: Path, output: Path, prior: Path,
                   allow_cloud: bool, allow_devices: bool, catalog_fn, engine_factory,
                   image_loader, dataset_loader, generated_at: str | None,
                   trace_id: str, pin_sources: dict) -> dict:
    dataset = (dataset_loader or load_dataset)(dataset_manifest)
    _log(trace_id, "dataset_loaded", images=len(dataset["fixtures"]),
         fixture_hash=dataset["fixture_hash"][:16])
    descriptors = load_catalog(catalog_fn)
    _log(trace_id, "catalog_loaded", descriptors=len(descriptors))
    pins = resolve_pins(dataset, descriptors)
    _log(trace_id, "pins_resolved", pin_names=sorted(pins))
    scores = load_scores(os.environ.get("KYLIN_SCORE_DIR", "").strip())
    factory = engine_factory or default_engine_factory
    loader = image_loader or default_image_loader
    rows = []
    for descriptor in descriptors:
        policy, skip_reason = descriptor_policy(descriptor, allow_cloud, allow_devices)
        base = {
            "id": descriptor["id"], "type": descriptor["type"],
            "implementation": descriptor["implementation"],
            "display_name": descriptor["display_name"],
            "available": descriptor["available"],
            "capabilities": descriptor["capabilities"],
            "policy": policy or {"flags": None, "allow_cloud": allow_cloud,
                                 "allow_devices": allow_devices,
                                 "source": "not created"},
        }
        if policy is None:
            base.update({"status": "SKIP", "skip_reason": skip_reason,
                         "latency": {}, "resource": {}, "accuracy": {},
                         "usage": {}})
            rows.append(base)
            _log(trace_id, "descriptor_skipped", descriptor=descriptor["id"],
                 reason=skip_reason)
            continue
        engine = None
        phase = "engine creation"
        creation_seconds = na("engine creation failed")
        started = time.perf_counter()
        try:
            engine = factory(descriptor, policy)
            creation_seconds = round(time.perf_counter() - started, 3)
            phase = "measurement"
            metrics = measure(engine, dataset["fixtures"], loader, trace_id)
        except Exception as exc:
            base.update({
                "status": "FAIL",
                "error": f"{type(exc).__name__} during {phase}",
                "skip_reason": "",
                "latency": {}, "resource": {}, "accuracy": {}, "usage": {},
            })
            rows.append(base)
            _log(trace_id, "descriptor_failed", descriptor=descriptor["id"],
                 error_type=type(exc).__name__, phase=phase)
            continue
        finally:
            close = getattr(engine, "close", None) if engine is not None else None
            if callable(close):
                close()
        score = scores.get(descriptor["id"])
        raw = score["raw"] if score else {}
        staged = pins["staged_assets"].get(descriptor["id"])
        resource = dict(metrics)
        resource["engine_creation_seconds"] = creation_seconds
        resource["staged_asset_bytes"] = (
            staged if staged is not None
            else na("no staged asset size in release manifest"))
        resource["server_side"] = na("server side not measured")
        score_tokens = (score["usage"].get("tokens")
                        if score and score["usage"] else None)
        usage = {
            "tokens": (score_tokens if score_tokens is not None
                       else metrics["usage_tokens"]
                       if metrics["usage_tokens"] is not None
                       else na("no token usage reported")),
            "cost": (score["cost"] if score and score["cost"]
                     else na("no cost metadata reported")),
        }
        base.update({
            "status": "PASS" if descriptor["available"] else "SKIP",
            "skip_reason": "",
            "latency": {key: metrics[key] for key in (
                "per_image_ms", "p50_ms", "p95_ms", "throughput_images_per_s",
                "passes")},
            "resource": resource,
            "accuracy": {"profile": "raw", "raw": raw if raw else na("no approved score"),
                         "source": score["source"] if score else na("no approved score")},
            "usage": usage,
        })
        rows.append(base)
        _log(trace_id, "descriptor_measured", descriptor=descriptor["id"],
             samples=len(metrics["per_image_ms"]))
    comparison = compare(rows, prior, pins, dataset["fixture_hash"])
    advice = recommendation(comparison)
    report = build_report(
        release=release, git_sha=pins["git_sha"],
        generated_at=generated_at or _utcnow(), pins=pins, dataset=dataset,
        descriptors=rows, allow_cloud=allow_cloud, allow_devices=allow_devices,
        comparison=comparison, advice=advice, prior_path=prior,
        pin_sources=pin_sources)
    output_dir = write_report(report, output)
    _log(trace_id, "run_complete", report=str(output_dir / "release-performance.json"),
         regressed=len(advice["affected_descriptor_ids"]))
    return report


def main(argv: list[str] | None = None, **injections) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True)
    parser.add_argument("--dataset-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prior-report", required=True, type=Path)
    parser.add_argument("--allow-cloud", action="store_true")
    parser.add_argument("--allow-devices", action="store_true")
    parser.add_argument("--confirm-manual", action="store_true")
    parser.add_argument("--auto", action="store_true",
                        help="derive unset pins from repo/host and installed/staged libs")
    parser.add_argument("--auto-build", action="store_true",
                        help="with --auto, build the host core when no facade library is found")
    args = parser.parse_args(argv)
    kwargs = {"release": args.release, "dataset_manifest": args.dataset_manifest,
              "output": args.output, "prior": args.prior_report,
              "allow_cloud": args.allow_cloud, "allow_devices": args.allow_devices,
              "confirm_manual": args.confirm_manual, "auto": args.auto,
              "auto_build": args.auto_build}
    kwargs.update(injections)
    try:
        report = run(**kwargs)
    except ReportError as exc:
        print(f"release performance report failed: {exc}", file=sys.stderr)
        return 1
    print(args.output / "release-performance.json")
    _ = report
    return 0


if __name__ == "__main__":
    sys.exit(main())
