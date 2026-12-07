"""Reader/stager for KylinOCR's single consumer-side module contract.

The committed table is ``configs/module-contract.json``. This module only reads
and applies it; it never scans a system library directory and never reads a
module-location environment variable.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTRACT_PATH = REPO_ROOT / "configs" / "module-contract.json"

MODULE_LOCATION_VARS = (
    "KYLINMASK_DIR",
    "KYLINMASK_LIBDIR",
    "KYLINMASK_INCLUDE_DIR",
    "KYLINMASK_ANDROID_DIR",
    "KYLINMASK_IOS_DIR",
    "KYLINMASK_OHOS_DIR",
    "KYLIN_KYLINMASK_DIR",
    "KYLIN_ORT_LIBDIR",
    "KYLIN_OCR_ORT_LIBDIR",
    "KYLIN_OCR_LIB_DIR",
    "DYLD_LIBRARY_PATH",
    "LD_LIBRARY_PATH",
    "NODE_PATH",
)

FORBIDDEN_PATH_TOKENS = (
    "/usr/lib",
    "/usr/local/lib",
    "System32",
    "/System/Library/Frameworks",
)

REQUIRED_FIELDS = (
    "module_id",
    "origin",
    "version_pin",
    "platform_slices",
    "language_binding",
    "native_file_names",
    "dev_materialization_path",
    "build_stage_path",
    "install_path",
    "runtime_resolver",
    "integrity_proof",
)


def load_contract(path: Path | None = None) -> dict:
    """Load and structurally validate the committed module table."""
    source = path or CONTRACT_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read module contract %s: %s" % (source, exc)) from exc
    modules = data.get("modules")
    if not isinstance(modules, list) or not modules:
        raise ValueError("module contract: modules must be a non-empty list")
    for module in modules:
        missing = [field for field in REQUIRED_FIELDS if not module.get(field)]
        if missing:
            raise ValueError("module contract: %s is missing %s" % (
                module.get("module_id", "<unknown>"), ", ".join(missing)))
        slices = module["platform_slices"]
        if not isinstance(slices, list) or not slices:
            raise ValueError("module contract: %s has no platform_slices"
                             % module["module_id"])
        names = module["native_file_names"]
        required_keys = {os_key_for(str(slice_)) for slice_ in slices}
        missing_keys = sorted(key for key in required_keys if not names.get(key))
        if missing_keys:
            raise ValueError("module contract: %s native_file_names lacks %s"
                             % (module["module_id"], ", ".join(missing_keys)))
    for token in FORBIDDEN_PATH_TOKENS:
        if token in source.read_text(encoding="utf-8"):
            raise ValueError("module contract: system library path %r is forbidden"
                             % token)
    return data


def module_by_id(module_id: str, path: Path | None = None) -> dict:
    for module in load_contract(path)["modules"]:
        if module["module_id"] == module_id:
            return module
    raise ValueError("module contract: unknown module %r" % module_id)


def os_key_for(slug: str) -> str:
    return slug.split("-", 1)[0]


def host_platform_slug() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system not in ("windows", "darwin", "linux"):
        raise ValueError("unsupported host OS for module staging: %s" % system)
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64" if machine in (
        "x86_64", "amd64") else ""
    if not arch:
        raise ValueError("unsupported host architecture for module staging: %s"
                         % machine)
    return "%s-%s" % (system, arch)


def native_file_names(module_id: str, slug: str,
                      path: Path | None = None) -> list[str]:
    value = module_by_id(module_id, path)["native_file_names"][os_key_for(slug)]
    if isinstance(value, str):
        return [value]
    return list(value)


def native_file_name(module_id: str, slug: str,
                     path: Path | None = None) -> str:
    return native_file_names(module_id, slug, path)[0]


def clean_env(base: dict | None = None) -> dict:
    """Drop every inherited module-location variable before a dependent run."""
    env = dict(os.environ if base is None else base)
    for key in MODULE_LOCATION_VARS:
        env.pop(key, None)
    return env


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_expected_digest(module_id: str, slug: str, source: Path,
                           path: Path | None = None) -> str:
    """Return the source digest, failing when the contract pins a different one."""
    source = Path(source)
    actual = sha256_file(source)
    expected = (module_by_id(module_id, path).get("expected_sha256", {})
                .get(slug, {}).get(source.name))
    if expected and actual != str(expected).lower():
        raise ValueError(
            "%s digest mismatch for %s on %s: expected %s, got %s; materialize "
            "the pinned canonical slice" % (module_id, source.name, slug,
                                            expected, actual))
    return actual


def missing_module_message(module_id: str, expected: Path, slug: str) -> str:
    return ("%s_unavailable: %s not found under the app-owned bundle at %s for %s; "
            "run `python3 scripts/pull-kylinmask.py` and "
            "`python3 scripts/build.py build --platform %s` first"
            % (module_id, expected.name, expected.parent, slug, slug))


def _mask_source(mask_root: Path, slug: str) -> Path:
    name = native_file_name("kylinmask", slug)
    direct = mask_root / "lib" / name
    if direct.is_file():
        return direct
    addressed = mask_root / "lib" / slug / name
    if addressed.is_file():
        return addressed
    return direct


def _ocr_source(ocr_bin: Path, name: str) -> Path:
    """Resolve a built core from the flat bin/ or a multi-config generator slot."""
    candidates = [ocr_bin / name]
    candidates += [ocr_bin / cfg / name for cfg in (
        "Release", "Debug", "RelWithDebInfo", "MinSizeRel")]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return ocr_bin / name


def stage_modules(root: Path, slug: str, ocr_bin_dir: Path | None = None,
                  mask_root: Path | None = None,
                  stage_wrappers: bool = False,
                  onnx_libdir: Path | str | None = None) -> dict:
    """Stage declared modules into the app-owned bundle with sha256 proof.

    ``root`` is the build config's ``stage/`` directory. The external
    KylinMask slice, the self-built OCR core and the declared ONNX Runtime
    slice are copied into ``root/lib``; wrapper-local copies are optional
    build output, never committed bytes. ``onnx_libdir`` is the build-time
    materialization input, never a runtime lookup path.
    """
    load_contract()
    bundle = root / "lib"
    bundle.mkdir(parents=True, exist_ok=True)
    staged: dict[str, dict] = {}

    mask_root = mask_root or (REPO_ROOT / "vendor" / "kylinmask")
    mask_src = _mask_source(mask_root, slug)
    mask_name = native_file_name("kylinmask", slug)
    if not mask_src.is_file() or mask_src.stat().st_size == 0:
        raise FileNotFoundError(
            missing_module_message("kylinmask", bundle / mask_name, slug))
    mask_target = bundle / mask_name
    mask_target.write_bytes(mask_src.read_bytes())
    staged["kylinmask"] = {
        "path": mask_target,
        "source": mask_src,
        "sha256": sha256_file(mask_target),
    }
    if os_key_for(slug) == "windows":
        aux = mask_src.with_name("kylinmask.dll.lib")
        if aux.is_file():
            (bundle / aux.name).write_bytes(aux.read_bytes())

    ocr_bin = ocr_bin_dir or (root.parent / "bin")
    ocr_files = []
    for name in native_file_names("kylinocr-core", slug):
        src = _ocr_source(ocr_bin, name)
        if src.is_file() and src.stat().st_size > 0:
            target = bundle / name
            target.write_bytes(src.read_bytes())
            ocr_files.append({"path": target, "source": src,
                              "sha256": sha256_file(target)})
    if not ocr_files:
        expected = bundle / native_file_name("kylinocr-core", slug)
        raise FileNotFoundError(
            missing_module_message("kylinocr-core", expected, slug))
    staged["kylinocr-core"] = {
        "path": ocr_files[0]["path"],
        "files": ocr_files,
        "sha256": ocr_files[0]["sha256"],
    }

    if onnx_libdir is not None:
        ort_dir = Path(onnx_libdir)
        ort_files = []
        for name in native_file_names("onnxruntime", slug):
            if "*" in name:
                candidates = sorted(ort_dir.glob(name))
            elif os_key_for(slug) == "linux" and name.endswith(".so"):
                candidates = sorted(ort_dir.glob(name + "*"))
            else:
                candidates = [ort_dir / name]
            for source in candidates:
                if not source.is_file() or source.stat().st_size == 0:
                    continue
                digest = verify_expected_digest("onnxruntime", slug, source)
                target = bundle / source.name
                target.write_bytes(source.read_bytes())
                if os.name != "nt":
                    os.chmod(target, 0o644)
                ort_files.append({"path": target, "source": source,
                                  "sha256": digest})
        if not ort_files:
            expected = bundle / native_file_name("onnxruntime", slug)
            raise FileNotFoundError(
                missing_module_message("onnxruntime", expected, slug))
        staged["onnxruntime"] = {
            "path": ort_files[0]["path"],
            "files": ort_files,
            "sha256": ort_files[0]["sha256"],
        }

    if stage_wrappers:
        for rel in ("wrappers/python/kylin_ocr/native",
                    "wrappers/dart/lib/native"):
            target_dir = REPO_ROOT / rel
            target_dir.mkdir(parents=True, exist_ok=True)
            for item in ocr_files:
                (target_dir / item["path"].name).write_bytes(
                    item["path"].read_bytes())

    return {"root": root, "bundle_dir": bundle, "modules": staged}
