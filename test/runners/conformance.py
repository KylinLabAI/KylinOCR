#!/usr/bin/env python3
"""Cross-channel conformance harness (benchmark doc §8, §12 AC-3/6/7/18).

One harness for every channel, not one runner per platform. The matrix is
enumerated in full and every cell gets an explicit result:

    system              -> 1 cell per fixture
    localAi             -> 3 v6-tier cells per fixture
    cloud               -> 1 cell per vendor per fixture

A cell is `PASS` only when the channel really ran, the driver attributed the
call to that channel with `fallback_used=false`, and the output matches the
recorded golden. An unavailable tool, artifact, credential, tier, vendor or
golden is `SKIP-with-reason`; nothing is silently dropped and a skip never
counts as a pass.

Prompts, fixture rules and the memory budget are shared with
`device_harness.py` so both harnesses ship the same case set.

Usage:
  python3 test/runners/conformance.py --cases benchmark \
      --report "$TMPDIR/KylinOCR/conformance/run1.json"
  python3 test/runners/conformance.py --write-golden     # provision once
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import dataset_intake  # noqa: E402  (sibling module, approved-dataset gate)
import device_harness  # noqa: E402  (sibling module, shared fixture rules)

DEFAULT_FIXTURES = SDK_ROOT / "test" / "core" / "testfiles" / "performance"
DEFAULT_GOLDEN = HERE / "golden.json"


def _staged_lib_dir() -> Path:
    """The app-owned host-stage library directory used by default."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    slug = ("darwin" if system == "darwin" else "windows" if system == "windows"
            else "linux") + "-" + arch
    return SDK_ROOT / "build" / slug / "release" / "stage" / "lib"
# Keys are the facade catalog implementation ids (benchmark_report REQUIRED_ROWS
# and the selection policy use the same ids); the models.manifest profile name
# for each key lives in _MANIFEST_PROFILE.
TIERS = ("ppocr-v6-tiny", "ppocr-v6-small", "ppocr-v6-medium")
_MANIFEST_PROFILE = {
    "ppocr-v6-tiny": "v6Tiny",
    "ppocr-v6-small": "v6Small",
    "ppocr-v6-medium": "v6Medium",
}
VENDORS = ("deepseek", "glm", "qwen")

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_SKIP = "SKIP"

IMG_WIDTH = 640


class UnsupportedImage(RuntimeError):
    """The fixture cannot be decoded with the stdlib-only decoder."""


@dataclass
class Observation:
    status: str
    reason: str = ""
    selected_channel: str = ""
    fallback_used: bool = False
    blocks: int = 0
    text: str = ""
    latency_ms: int = 0
    orientation: str | None = None
    provider_id: str = ""
    vendor_model_id: str = ""
    capabilities: dict | None = None
    token_usage: dict | None = None
    audit: dict | None = None
    trace: list | None = None
    trace_id: str = ""

    def as_dict(self) -> dict:
        payload = {
            "status": self.status,
            "reason": self.reason,
            "selected_channel": self.selected_channel,
            "fallback_used": self.fallback_used,
            "blocks": self.blocks,
            "text": self.text,
            "latency_ms": self.latency_ms,
            "orientation": self.orientation,
        }
        for key in ("provider_id", "vendor_model_id", "capabilities",
                    "token_usage", "audit", "trace", "trace_id"):
            value = getattr(self, key)
            if value:
                payload[key] = value
        return payload


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decode_png(path: Path) -> tuple[bytes, int, int]:
    """Minimal PNG decoder: 8-bit RGB/RGBA, non-interlaced, all 5 filters."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise UnsupportedImage(f"{path.name}: not a PNG")
    pos, idat = 8, b""
    width = height = depth = color = interlace = None
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, depth, color, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if depth != 8 or color not in (2, 6) or interlace != 0:
        raise UnsupportedImage(
            f"{path.name}: unsupported PNG (bit_depth={depth}, color_type={color}, "
            f"interlace={interlace}); export 8-bit non-interlaced RGB/RGBA")
    channels = 3 if color == 2 else 4
    stride = width * channels
    raw = zlib.decompress(idat)
    pixels = bytearray(height * stride)
    prior = bytearray(stride)
    cursor = 0
    for row in range(height):
        filter_type = raw[cursor]
        cursor += 1
        line = bytearray(raw[cursor:cursor + stride])
        cursor += stride
        if filter_type == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                line[i] = (line[i] + prior[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prior[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = prior[i]
                upleft = prior[i - channels] if i >= channels else 0
                estimate = left + up - upleft
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - upleft)
                predictor = left if pa <= pb and pa <= pc else (up if pb <= pc else upleft)
                line[i] = (line[i] + predictor) & 0xFF
        elif filter_type != 0:
            raise UnsupportedImage(f"{path.name}: unknown PNG filter {filter_type}")
        pixels[row * stride:(row + 1) * stride] = line
        prior = line
    if channels == 4:
        rgb = bytearray(width * height * 3)
        for i in range(width * height):
            rgb[i * 3:i * 3 + 3] = pixels[i * 4:i * 4 + 3]
        return bytes(rgb), width, height
    return bytes(pixels), width, height


def decode_ppm(path: Path) -> tuple[bytes, int, int]:
    data = path.read_bytes()
    if not data.startswith(b"P6"):
        raise UnsupportedImage(f"{path.name}: only binary PPM (P6) is supported")
    fields, cursor = [], 2
    while len(fields) < 3:
        while cursor < len(data) and data[cursor:cursor + 1].isspace():
            cursor += 1
        end = cursor
        while end < len(data) and not data[end:end + 1].isspace():
            end += 1
        fields.append(int(data[cursor:end]))
        cursor = end
    cursor += 1
    width, height, peak = fields
    if peak != 255:
        raise UnsupportedImage(f"{path.name}: only 8-bit PPM is supported")
    pixels = data[cursor:]
    if len(pixels) != width * height * 3:
        raise UnsupportedImage(f"{path.name}: PPM payload is truncated")
    return pixels, width, height


def decode_image(path: Path) -> tuple[bytes, int, int]:
    suffix = path.suffix.lower()
    if suffix == ".png":
        return decode_png(path)
    if suffix == ".ppm":
        return decode_ppm(path)
    raise UnsupportedImage(
        f"{path.name}: no stdlib decoder for {suffix}; export a PNG/PPM copy")


class ChannelRunner:
    """One channel of the matrix. `keys()` are descriptor implementation ids
    (localAi tiers, system host descriptors) or vendors (cloud)."""

    channel = "abstract"

    def keys(self) -> list[str]:
        return []

    def probe(self, key: str) -> tuple[bool, str]:
        return False, "channel runner not implemented"

    def run(self, key: str, fixture: device_harness.Fixture) -> Observation:
        raise NotImplementedError

    def check_attribution(self, observation: Observation) -> str:
        if observation.selected_channel != self.channel:
            return (f"selected_channel={observation.selected_channel!r} "
                    f"!= {self.channel!r}")
        if observation.fallback_used:
            return "fallback_used=true; the conformance chain must be empty"
        return ""


def _system_command_tokens(command: str) -> list[str]:
    """Split a bridge command without eating Windows backslashes in paths."""
    tokens = shlex.split(command, posix=(os.name != "nt"))
    if os.name == "nt":
        tokens = [token[1:-1] if len(token) >= 2 and token[0] == token[-1] == '"'
                  else token for token in tokens]
    return tokens


class SystemRunner(ChannelRunner):
    """Host OS OCR through an explicitly configured bridge command."""

    channel = "system"

    def keys(self) -> list[str]:
        # The host's system descriptor implementation id (facade catalog);
        # Linux has no system descriptor.
        return {"Darwin": ["apple-vision"],
                "Windows": ["windows-auto"]}.get(platform.system(), [])

    def probe(self, key: str) -> tuple[bool, str]:
        command = os.environ.get("KYLIN_SYSTEM_OCR_CMD", "").strip()
        if not command:
            return False, ("no host system-OCR bridge configured; set "
                           "KYLIN_SYSTEM_OCR_CMD to a program taking <image> and "
                           "printing {\"blocks\":[{\"text\":...}]}")
        tokens = _system_command_tokens(command)
        if not tokens:
            return False, "KYLIN_SYSTEM_OCR_CMD has no executable token"
        if not Path(tokens[0]).exists() and not shutil.which(tokens[0]):
            return False, f"KYLIN_SYSTEM_OCR_CMD not found: {command}"
        return True, ""

    def run(self, key: str, fixture: device_harness.Fixture) -> Observation:
        started = time.monotonic()
        proc = subprocess.run(
            _system_command_tokens(os.environ["KYLIN_SYSTEM_OCR_CMD"])
            + [str(fixture.image)],
            capture_output=True, text=True, timeout=300,
        )
        latency = int((time.monotonic() - started) * 1000)
        if proc.returncode != 0:
            raise RuntimeError(f"system bridge exited {proc.returncode}: "
                               f"{(proc.stderr or proc.stdout).strip()}")
        payload = json.loads(proc.stdout)
        blocks = payload.get("blocks", [])
        has_text = (isinstance(blocks, list) and any(
            isinstance(block, dict) and str(block.get("text", "")).strip()
            for block in blocks))
        if not has_text:
            raise RuntimeError(
                "system bridge returned no text blocks; a measured cell needs "
                "{\"blocks\":[{\"text\":...}]} with at least one non-empty text")
        return Observation(
            status=STATUS_PASS,
            selected_channel=self.channel,
            blocks=len(blocks),
            text="\n".join(str(block.get("text", "")) for block in blocks),
            latency_ms=latency,
            orientation=payload.get("orientation"),
        )


class LocalAiRunner(ChannelRunner):
    """The on-device core through the Python binding, one cell per v6 tier."""

    channel = "localAi"

    def __init__(self, lib_dir: Path | None, models: Path):
        self.lib_dir = lib_dir
        self.models = models
        self._engines: dict[str, object] = {}

    def keys(self) -> list[str]:
        return list(TIERS)

    def _profiles(self) -> tuple[dict, str]:
        manifest = self.models / "models.manifest"
        if not manifest.is_file():
            return {}, f"{manifest} not found"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return {}, f"{manifest} is not valid JSON: {exc}"
        profiles = payload.get("profiles")
        if not isinstance(profiles, dict):
            return {}, f"{manifest} has no 'profiles' map"
        return profiles, ""

    def _lib_ok(self) -> tuple[bool, str]:
        if self.lib_dir is None:
            return False, "no --lib-dir given"
        for name in ("libkylin_ocr.dylib", "libkylin_ocr.so", "kylin_ocr.dll"):
            if (self.lib_dir / name).is_file():
                return True, ""
        return False, f"no libkylin_ocr.[dylib|so|dll] in {self.lib_dir}"

    def probe(self, key: str) -> tuple[bool, str]:
        lib_ok, lib_reason = self._lib_ok()
        if not lib_ok:
            return False, lib_reason
        profiles, manifest_reason = self._profiles()
        if manifest_reason:
            return False, f"{manifest_reason}; tier {key} is SKIP-with-reason (no pinned assets)"
        profile = profiles.get(_MANIFEST_PROFILE.get(key, key))
        if not isinstance(profile, dict):
            return False, f"tier {key} is not registered in models.manifest"
        if profile.get("status") not in (None, "ready"):
            return False, f"tier {key}: {profile.get('status') or profile.get('reason')}"
        missing = [name for name in ("det", "rec", "dict")
                   if not (self.models / str(profile.get(name, ""))).is_file()]
        if missing:
            return False, f"tier {key}: missing model files {missing}"
        return True, ""

    def run(self, key: str, fixture: device_harness.Fixture) -> Observation:
        try:
            rgb, width, height = decode_image(fixture.image)
        except UnsupportedImage as exc:
            raise RuntimeError(f"SKIP-with-reason: {exc}") from exc
        sys.path.insert(0, str(SDK_ROOT / "wrappers" / "python"))
        from kylin_ocr import KylinOcr, set_lib_dir  # noqa: PLC0415 - optional dependency
        if self.lib_dir is not None:
            set_lib_dir(str(self.lib_dir))

        engine = self._engines.get(key)
        if engine is None:
            profiles, reason = self._profiles()
            if reason:
                raise RuntimeError(f"SKIP-with-reason: {reason}")
            profile = profiles[_MANIFEST_PROFILE.get(key, key)]
            engine = KylinOcr(self.models / profile["det"], self.models / profile["rec"],
                             self.models / profile["dict"])
            self._engines[key] = engine
        started = time.monotonic()
        results = engine.recognize(rgb, width, height)
        latency = int((time.monotonic() - started) * 1000)
        return Observation(
            status=STATUS_PASS,
            selected_channel=self.channel,
            blocks=len(results),
            text="\n".join(str(item["text"]) for item in results),
            latency_ms=latency,
        )


CLOUD_VENDOR_CONTRACTS = {
    "deepseek": {
        "default_endpoint": "https://api.deepseek.com",
        "default_model": "deepseek-flash",
        "credential_env": "DEEPSEEK_API_KEY",
    },
    "glm": {
        "default_endpoint": "https://open.bigmodel.cn",
        "default_model": "glm-ocr",
        "credential_env": "GLM_API_KEY",
    },
    "qwen": {
        # Qwen workspaces are regional; no usable global endpoint exists.
        "default_endpoint": "",
        "default_model": "qwen3.5-ocr",
        "credential_env": "DASHSCOPE_API_KEY",
    },
}


def _cloud_config(vendor: str) -> dict:
    """Build non-secret profile config for the core cloud C ABI."""
    contract = CLOUD_VENDOR_CONTRACTS[vendor]
    credential_env = contract["credential_env"]
    if not os.environ.get(credential_env) and os.environ.get("KYLIN_CLOUD_TOKEN"):
        credential_env = "KYLIN_CLOUD_TOKEN"
    endpoint = (os.environ.get(f"KYLIN_CLOUD_ENDPOINT_{vendor.upper()}")
                or os.environ.get("KYLIN_CLOUD_ENDPOINT")
                or contract["default_endpoint"]).rstrip("/")
    profile = os.environ.get(f"KYLIN_CLOUD_PROFILE_{vendor.upper()}", "")
    # The profile env var is only an opt-in marker; the vendor model has its own
    # override. Treating "core-profile" as a model name made the conformance
    # gate depend on a fixture string instead of the contract default.
    model = (os.environ.get(f"KYLIN_CLOUD_MODEL_{vendor.upper()}")
             or contract["default_model"])
    config = {
        "vendor": vendor,
        "endpoint": endpoint,
        "model": model,
        "credentialEnvVar": credential_env,
        "allowList": [],  # filled with the resolved fixture path in run()
    }
    if vendor == "glm" and os.environ.get("KYLIN_GLM_AUTH_SCHEME", "bearer").lower() in (
            "raw", "raw_key", "rawkey"):
        config["authScheme"] = "raw"
    if vendor == "qwen":
        config["minPixels"] = int(os.environ.get("QWEN_MIN_PIXELS", "3072"))
        config["maxPixels"] = int(os.environ.get("QWEN_MAX_PIXELS", "8388608"))
    if endpoint.startswith("http://127.0.0.1") or endpoint.startswith(
            "http://localhost") or endpoint.startswith("http://[::1]"):
        config["allowLoopbackHttp"] = True
    return config


class CloudRunner(ChannelRunner):
    """Cloud cells. All vendor work is delegated to `libkylin_cloud`.

    The harness supplies only non-secret profile configuration, the synthetic
    image path and environment credentials. Requests, responses, limits,
    audit and trace are core-owned; no vendor logic exists in this runner.
    """

    channel = "cloud"

    def keys(self) -> list[str]:
        return list(VENDORS)

    def __init__(self, synthetic_root: Path, cloud_class=None):
        self.synthetic_root = synthetic_root
        self._cloud_class = cloud_class
        self.last_audit: dict | None = None
        self.last_trace: list = []

    def _cloud(self):
        if self._cloud_class is not None:
            return self._cloud_class
        sys.path.insert(0, str(SDK_ROOT / "wrappers" / "python"))
        from kylin_ocr import KylinCloud  # noqa: PLC0415 - optional dependency
        return KylinCloud

    def probe(self, key: str) -> tuple[bool, str]:
        if key not in CLOUD_VENDOR_CONTRACTS:
            return False, f"unknown cloud vendor {key}"
        if not os.environ.get(f"KYLIN_CLOUD_PROFILE_{key.upper()}"):
            return False, (f"no vendor profile for {key}; set "
                           f"KYLIN_CLOUD_PROFILE_{key.upper()}")
        if not _cloud_config(key)["endpoint"]:
            return False, (f"no endpoint for {key}; set KYLIN_CLOUD_ENDPOINT_{key.upper()} "
                           "(Qwen requires a regional workspace endpoint)")
        contract = CLOUD_VENDOR_CONTRACTS[key]
        if not os.environ.get("KYLIN_CLOUD_TOKEN") and not os.environ.get(
                contract["credential_env"]):
            return False, (f"no credential for {key}; set {contract['credential_env']} "
                           "or KYLIN_CLOUD_TOKEN")
        if self._cloud_class is None:
            sys.path.insert(0, str(SDK_ROOT / "wrappers" / "python"))
            from kylin_ocr import cloud_available  # noqa: PLC0415 - optional dep
            if not cloud_available():
                return False, "libkylin_cloud is unavailable or lacks the C ABI"
        return True, ""

    def run(self, key: str, fixture: device_harness.Fixture) -> Observation:
        self.last_audit = None
        self.last_trace = []
        try:
            resolved = fixture.image.resolve()
            resolved.relative_to(self.synthetic_root.resolve())
        except ValueError as exc:
            raise RuntimeError(
                "SKIP-with-reason: fixture is not synthetic; the cloud lane refuses "
                "real images (privacy allow-list)") from exc
        available, reason = self.probe(key)
        if not available:
            raise RuntimeError(f"SKIP-with-reason: {reason}")

        config = _cloud_config(key)
        config["allowList"] = [str(resolved)]
        suffix = fixture.image.suffix.lower()
        mime = {".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp", ".pdf": "application/pdf"}.get(suffix)
        if mime is None:
            raise RuntimeError(f"SKIP-with-reason: unsupported fixture type {suffix}")

        def audit(entry):
            self.last_audit = dict(entry)

        def trace(entry):
            self.last_trace.append(dict(entry))

        started = time.monotonic()
        cloud = self._cloud()(config)
        try:
            cloud.set_audit_sink(audit)
            cloud.set_trace_sink(trace)
            pdf_page_count = -1
            if mime == "application/pdf":
                # The SDK does not parse PDFs. PDF cells need an explicit page
                # count to enforce the documented GLM 100-page limit.
                pdf_page_count = int(os.environ.get("KYLIN_PDF_PAGE_COUNT", "0"))
                if pdf_page_count <= 0:
                    raise RuntimeError(
                        "SKIP-with-reason: PDF cell needs KYLIN_PDF_PAGE_COUNT 1..100")
            result = cloud.recognize(
                fixture.image.read_bytes(), mime, str(resolved),
                pdf_page_count=pdf_page_count)
        finally:
            cloud.close()
        latency = int((time.monotonic() - started) * 1000)

        blocks = result.get("blocks", [])
        usage = result.get("usage", {})
        if not isinstance(blocks, list):
            raise ValueError("core cloud result has no block list")
        capabilities = {
            "has_bbox": any(bool(block.get("has_bbox")) for block in blocks),
            "has_confidence": any(bool(block.get("has_confidence")) for block in blocks),
            "supports_pdf": key == "glm",
        }
        return Observation(
            status=STATUS_PASS,
            selected_channel=self.channel,
            blocks=len(blocks),
            text="\n".join(str(block.get("text", "")) for block in blocks),
            latency_ms=latency,
            provider_id=key,
            vendor_model_id=config["model"],
            capabilities=capabilities,
            token_usage=usage or None,
            audit=self.last_audit,
            trace=self.last_trace or None,
            trace_id=(self.last_audit or {}).get("trace_id", ""),
        )


def _normalise(text: str) -> str:
    return " ".join(text.split())


def _orientation_from_name(name: str) -> str:
    upper = name.upper()
    for token in ("CCW90", "CW90", "CW180", "CW0"):
        if token in upper:
            return token
    return "CW0"


def compare_with_golden(observation: Observation, golden: dict | None) -> Observation:
    """Turn a raw observation into PASS/FAIL/SKIP against the recorded golden."""
    if golden is None:
        observation.status = STATUS_SKIP
        observation.reason = "SKIP-with-reason: no golden recorded for this cell"
        return observation
    expected_blocks = golden.get("blocks")
    expected_text = golden.get("text", "")
    if expected_blocks is None:
        observation.status = STATUS_SKIP
        observation.reason = "SKIP-with-reason: golden has no blocks field"
        return observation
    if observation.blocks != expected_blocks:
        observation.status = STATUS_FAIL
        observation.reason = f"block count {observation.blocks} != golden {expected_blocks}"
        return observation
    if _normalise(observation.text) != _normalise(expected_text):
        observation.status = STATUS_FAIL
        observation.reason = "text differs from golden"
        return observation
    observation.status = STATUS_PASS
    return observation


def golden_lookup(golden: dict, channel: str, key: str, fixture_name: str) -> dict | None:
    section = golden.get(channel)
    if not isinstance(section, dict):
        return None
    bucket = section if channel == "system" else section.get(key)
    if not isinstance(bucket, dict):
        return None
    entry = bucket.get(fixture_name)
    return entry if isinstance(entry, dict) else None


def _runners(args: argparse.Namespace) -> list[ChannelRunner]:
    synthetic = Path(os.environ.get("KYLIN_CLOUD_SYNTHETIC_DIR",
                                    SDK_ROOT / "test" / "fixtures" / "synthetic"))
    return [
        SystemRunner(),
        LocalAiRunner(args.lib_dir, args.models),
        CloudRunner(synthetic),
    ]


def approved_gt_for(dataset: dataset_intake.Dataset,
                    fixtures: list[device_harness.Fixture]) -> dict[str, dataset_intake.Label]:
    """Map selected fixture stems to approved labels, proving the bytes match.

    A stem match alone is not provenance: the fixture must hash to the manifest's
    `page_image_sha256`, otherwise an unrelated `test/core/testfiles/performance` image could
    be stamped with approved GT.
    """
    by_stem: dict[str, tuple[str, dataset_intake.Label]] = {}
    for name, label in dataset.by_image().items():
        stem = Path(name).stem
        if stem in by_stem:
            raise ValueError(
                f"{name}: fixture stem {stem!r} is ambiguous in the dataset")
        by_stem[stem] = (name, label)
    approved: dict[str, dataset_intake.Label] = {}
    for fixture in fixtures:
        match = by_stem.get(fixture.name)
        if match is None:
            continue
        image_name, label = match
        expected = label.page_image_sha256[image_name]
        if fixture.sha256 != expected:
            raise ValueError(
                f"{image_name}: fixture sha256 {fixture.sha256} does not match "
                f"the approved dataset {expected}")
        approved[fixture.name] = label
    if not approved:
        raise ValueError("no selected fixture is covered by the approved dataset")
    return approved


def _row_observation(runner: ChannelRunner, key: str,
                     fixture: device_harness.Fixture) -> Observation:
    available, reason = runner.probe(key)
    if not available:
        return Observation(status=STATUS_SKIP, reason=f"SKIP-with-reason: {reason}")
    try:
        observation = runner.run(key, fixture)
    except Exception as exc:  # noqa: BLE001 - a failed cell is a FAIL with a reason
        text = str(exc)
        skip = text.startswith("SKIP-with-reason:")
        audit = getattr(runner, "last_audit", None)
        return Observation(
            status=STATUS_SKIP if skip else STATUS_FAIL,
            reason=text,
            audit=dict(audit) if audit else None,
            trace_id=audit.get("trace_id", "") if audit else "",
        )
    attribution = runner.check_attribution(observation)
    if attribution:
        observation.status = STATUS_FAIL
        observation.reason = attribution
        return observation
    expected_orientation = _orientation_from_name(fixture.name)
    if observation.orientation and observation.orientation.upper() != expected_orientation:
        observation.status = STATUS_FAIL
        observation.reason = (f"orientation {observation.orientation} != "
                              f"{expected_orientation} from the fixture name")
        return observation
    return observation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--cases", default="benchmark")
    parser.add_argument("--models", type=Path, default=SDK_ROOT / "models")
    parser.add_argument("--lib-dir", type=Path, default=_staged_lib_dir(),
                        help="app-owned native core directory (defaults to the host stage)")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--write-golden", action="store_true")
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--dataset", type=Path, default=None,
                        help="approved dataset.manifest.json from the ocr_label export")
    parser.add_argument("--images", type=Path, default=None,
                        help="image folder of the approved export (default: the manifest's folder)")
    parser.add_argument("--allow-non-approved", action="store_true",
                        help="inspect an export with pending labels (never scores them)")
    parser.add_argument("--hypotheses-dir", type=Path, default=None,
                        help="folder for PASS hypotheses (default: $TMPDIR/KylinOCR/hypotheses)")
    parser.add_argument("--scorer", type=Path, default=None,
                        help="producer score_ocr.py; enables raw-only scored aggregates")
    parser.add_argument("--scores-out", type=Path, default=None,
                        help="folder for per-channel raw score files; each is a "
                             "`--score CHANNEL:TIER=PATH` input to benchmark_report.py")
    args = parser.parse_args(argv)

    if args.cases == "benchmark" and args.dataset is None:
        print("dataset intake failed: a benchmark run needs --dataset "
              "(approved dataset.manifest.json); regression is not a decision input",
              file=sys.stderr)
        return 1
    if args.scores_out is not None and args.scorer is None:
        print("--scores-out requires --scorer", file=sys.stderr)
        return 1
    if args.scorer is not None and args.dataset is None:
        print("--scorer requires --dataset", file=sys.stderr)
        return 1
    try:
        bundle = device_harness.scan_fixtures(args.fixtures, cases=args.cases)
    except device_harness.FixtureBundleError as exc:
        print(f"fixture error: {exc}", file=sys.stderr)
        return 1
    if not bundle.fixtures:
        print("no fixtures selected", file=sys.stderr)
        return 1

    dataset = None
    if args.dataset is not None:
        try:
            dataset = dataset_intake.load_dataset(
                args.dataset, args.images,
                require_approved=not args.allow_non_approved)
        except dataset_intake.DatasetError as exc:
            print(f"dataset intake failed: {exc}", file=sys.stderr)
            return 1

    golden = None
    if args.golden.is_file():
        golden = json.loads(args.golden.read_text(encoding="utf-8"))
    runners = _runners(args)

    approved_gt: dict[str, dataset_intake.Label] = {}
    if dataset is not None:
        try:
            approved_gt = approved_gt_for(dataset, bundle.fixtures)
        except ValueError as exc:
            print(f"dataset intake failed: {exc}", file=sys.stderr)
            return 1

    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    hypothesis_root: Path | None = None
    hypothesis_groups: dict[str, tuple[str, str]] = {}
    if dataset is not None:
        hypothesis_root = (args.hypotheses_dir
                           or Path(tempfile.gettempdir()) / "KylinOCR" / "hypotheses")
        hypothesis_root = hypothesis_root / run_id

    records: list[dict] = []
    for runner in runners:
        for key in runner.keys():
            for fixture in bundle.fixtures:
                observation = _row_observation(runner, key, fixture)
                if not args.write_golden and observation.status == STATUS_PASS:
                    observation = compare_with_golden(
                        observation,
                        golden_lookup(golden, runner.channel, key, fixture.name)
                        if golden else None,
                    )
                if (args.cases == "benchmark" and observation.status == STATUS_PASS
                        and fixture.name not in approved_gt):
                    observation.status = STATUS_SKIP
                    observation.reason = (
                        "SKIP-with-reason: a benchmark PASS requires an approved dataset label")
                prefix = "PASS" if observation.status == STATUS_PASS else observation.status
                print(f"{prefix} {runner.channel}/{key}/{fixture.name}"
                      + (f" ({observation.reason})" if observation.reason else ""))
                if fixture.name in approved_gt:
                    gt_source = approved_gt[fixture.name].gt_source
                elif fixture.label is not None:
                    gt_source = "legacy/unaudited"
                else:
                    gt_source = "none/performance-only"
                if (hypothesis_root is not None and observation.status == STATUS_PASS
                        and fixture.name in approved_gt):
                    group = f"{runner.channel}_{key}"
                    hypothesis_groups[group] = (runner.channel, key)
                    folder = hypothesis_root / group
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / f"{Path(fixture.name).stem}.kylinocr.txt").write_text(
                        observation.text, encoding="utf-8")
                records.append({
                    "channel": runner.channel,
                    "tier_or_vendor": key,
                    "descriptor_id": f"{runner.channel}/{key}",
                    "fixture": fixture.name,
                    "image_sha256": fixture.sha256,
                    "fallback_chain": [],
                    "dataset_version": dataset.dataset_version if dataset else None,
                    "gt_source": gt_source,
                    **observation.as_dict(),
                })

    if args.write_golden:
        if golden is None:
            golden = {}
        for record in records:
            if record["status"] != STATUS_PASS:
                continue
            section = golden.setdefault(record["channel"], {})
            bucket = section if record["channel"] == "system" else section.setdefault(
                record["tier_or_vendor"], {})
            bucket[record["fixture"]] = {
                "blocks": record["blocks"],
                "text": record["text"],
            }
        args.golden.write_text(json.dumps(golden, indent=2, sort_keys=True) + "\n",
                               encoding="utf-8")
        print(f"golden written: {args.golden}")

    report = {
        "run_id": run_id,
        "cases": args.cases,
        "fixtures": [{"name": f.name, "sha256": f.sha256} for f in bundle.fixtures],
        "performance_only": bundle.performance_only,
        "cells": records,
        "dataset": dataset.as_dict() if dataset is not None else None,
        "dataset_coverage": ({"covered": len(approved_gt),
                              "selected": len(bundle.fixtures)}
                             if dataset is not None else None),
        "summary": {
            "PASS": sum(1 for r in records if r["status"] == STATUS_PASS),
            "FAIL": sum(1 for r in records if r["status"] == STATUS_FAIL),
            "SKIP": sum(1 for r in records if r["status"] == STATUS_SKIP),
        },
    }
    # TODO-010: a run that executed nothing proves nothing. Deriving the exit
    # code from the failure count alone made an all-skipped report exit zero, so
    # an unprovisioned host looked green. An empty or all-skipped report is now a
    # failure with an explicit reason, while a normal run keeps its behaviour.
    summary = report["summary"]
    executed = summary["PASS"] + summary["FAIL"]
    summary["executed"] = executed
    if executed:
        summary["verdict"] = "MEASURED"
        summary["verdict_reason"] = ""
    else:
        summary["verdict"] = "UNMEASURED"
        if summary["SKIP"]:
            summary["verdict_reason"] = (
                "no case executed: all %d cell(s) are SKIP-with-reason — an "
                "unmeasured run cannot be green" % summary["SKIP"])
        else:
            summary["verdict_reason"] = (
                "no case executed: the report is empty — an unmeasured run "
                "cannot be green")
        print(summary["verdict_reason"], file=sys.stderr)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
    else:
        print(json.dumps(report["summary"]))

    if args.scores_out is not None:
        # One file per channel:key, exactly the `--score KEY=PATH` shape that
        # `benchmark_report.py` consumes.
        args.scores_out.mkdir(parents=True, exist_ok=True)
        specs: list[str] = []
        for group, (channel, key) in sorted(hypothesis_groups.items()):
            score_key = f"{channel}:{key}"
            try:
                payload = dataset_intake.score(dataset, hypothesis_root / group, args.scorer)
            except dataset_intake.DatasetError as exc:
                print(f"scoring failed: {exc}", file=sys.stderr)
                return 1
            path = args.scores_out / f"{score_key.replace(':', '_')}.json"
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
            specs.append(f"{score_key}={path}")
        print(f"scores written: {args.scores_out}")
        if specs:
            print("report input: " + " ".join(f"--score {spec}" for spec in specs))

    if report["summary"]["verdict"] != "MEASURED":
        return 1
    return 1 if report["summary"]["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
