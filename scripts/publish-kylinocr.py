#!/usr/bin/env python3
"""Publish the CI-built KylinOCR engine artifacts to KylinArtifacts.

Per kylinartifacts-adoption-plan.md §P3, publishes three products:
  kylinocr         native engine libs + headers per platform — from the GitHub
                   Release asset kylin_core-<ver>-<os>-<arch>.tar.gz
  kylinocr-models  ONNX models (~9 MB, platform-independent, published as
                   platform `any`) — from kylin_models-<ver>.tar.gz
  kylinocr-dart    kylin_ocr Dart/Flutter wrapper package (platform `any`) —
                   from kylin_ocr-<ver>.tar.gz

The engine binaries are NOT rebuilt locally: release.yml already builds and
ships them on the KylinLabAI/KylinOCR GitHub Releases — the same assets the
Option B flow (fetch_kylin_ocr.py) consumes. This script re-publishes them
through the KylinArtifacts channel so consumers can pull via pull.py /
kyart.py without github.com access.

Usage:
  python scripts/publish-kylinocr.py                    # version from kylin_ocr.version
  python scripts/publish-kylinocr.py --only libs        # one of: libs | models | dart
  python scripts/publish-kylinocr.py --version 0.0.2
  python scripts/publish-kylinocr.py --asset-platform windows-x86_64
                                                        # override the release
                                                        # asset's os-arch part
                                                        # (default: current host)

Env:
  KYLIN_OPC_DIR          workspace anchor for the KylinArtifacts tooling
  GITHUB_TOKEN / `gh`    authenticated access to the (private) GitHub release

Downloads go to $TEMP/KylinOCR/publish/ — never into the repo tree (AGENTS.md).
"""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = REPO_ROOT / "kylin_ocr.version"
GITHUB_REPO = "KylinLabAI/KylinOCR"
GITHUB_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{{tag}}"

PRODUCT_LIBS = "kylinocr"
PRODUCT_MODELS = "kylinocr-models"
PRODUCT_DART = "kylinocr-dart"

# Release-asset os/arch keys (fetch_kylin_ocr.py naming) ->
# KylinArtifacts platform keys (publish.py --platform).
OS_MAP = {"macos": "darwin", "windows": "windows", "linux": "linux"}
ARCH_MAP = {"x86_64": "amd64", "arm64": "arm64"}


def run(cmd):
    cmd = list(cmd)
    resolved = None
    if os.name == "nt":
        import shutil
        resolved = shutil.which(cmd[0])
    if resolved:
        cmd[0] = resolved
    print(f"==> {' '.join(cmd)}")
    result = subprocess.run(cmd)
    if result.returncode != 0:
        sys.exit(f"error: command failed (rc={result.returncode}): {' '.join(cmd)}")


def read_version():
    """Pinned version from kylin_ocr.version (e.g. `v0.0.2`)."""
    if not VERSION_FILE.is_file():
        sys.exit(f"error: version file not found: {VERSION_FILE} (pass --version)")
    return VERSION_FILE.read_text().strip()


def github_token():
    for env_name in ("GITHUB_TOKEN", "KYLINOCR_GITHUB_TOKEN"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    sys.exit("error: no GitHub token. Run `gh auth login` or set GITHUB_TOKEN.")


def gh_rest(url, accept="application/vnd.github+json"):
    req = urllib.request.Request(
        url, headers={"User-Agent": "publish-kylinocr",
                      "Accept": accept,
                      "Authorization": f"Bearer {github_token()}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"error: github api {e.code}: {url}")
    except urllib.error.URLError as e:
        sys.exit(f"error: network error: {e} — {url}")


def host_asset_os_arch():
    """Current host as a release-asset `os-arch` string (e.g. windows-x86_64)."""
    os_key = {"Darwin": "macos", "Linux": "linux",
              "Windows": "windows"}.get(platform.system(), platform.system().lower())
    arch_key = "x86_64" if platform.machine().lower() in ("x86_64", "amd64") else "arm64"
    return f"{os_key}-{arch_key}"


def to_kyart_platform(asset_os_arch):
    """windows-x86_64 -> windows-amd64; macos-arm64 -> darwin-arm64."""
    os_key, arch_key = asset_os_arch.split("-", 1)
    if os_key not in OS_MAP or arch_key not in ARCH_MAP:
        sys.exit(f"error: unsupported release asset platform '{asset_os_arch}' "
                 f"(known os: {sorted(OS_MAP)}, arch: {sorted(ARCH_MAP)})")
    return f"{OS_MAP[os_key]}-{ARCH_MAP[arch_key]}"


def resolve_kyart(cli_dir):
    if cli_dir:
        return Path(cli_dir) / "scripts" / "kyart.py"
    opc = os.environ.get("KYLIN_OPC_DIR")
    if opc:
        candidate = Path(opc).expanduser() / "KylinArtifacts" / "scripts" / "kyart.py"
        if candidate.is_file():
            return candidate
    sys.exit("error: cannot locate KylinArtifacts tooling — set KYLIN_OPC_DIR "
             "or pass --kylinartifacts-dir")


def publish(kyart, product, version, plat, path):
    run([sys.executable, str(kyart), "publish",
         "--product", product, "--version", version,
         "--platform", plat, "--file", str(path)])
    print(f"==> published {product} v{version} ({plat})")


def main():
    parser = argparse.ArgumentParser(
        description="Publish KylinOCR engine artifacts to KylinArtifacts.")
    parser.add_argument("--version", default=None,
                        help="override the pinned version (e.g. 0.0.2)")
    parser.add_argument("--only", choices=("libs", "models", "dart"), default=None,
                        help="publish a single product instead of all three")
    parser.add_argument("--asset-platform", default=None, metavar="OS-ARCH",
                        help="release-asset os-arch (e.g. windows-x86_64); "
                             "default: current host")
    parser.add_argument("--kylinartifacts-dir", default=None,
                        help="explicit path to the KylinArtifacts checkout")
    args = parser.parse_args()

    version = (args.version or read_version()).strip()
    version = version if version.startswith("v") else f"v{version}"
    ver = version.lstrip("v")

    asset_os_arch = args.asset_platform or host_asset_os_arch()
    kyart_plat = to_kyart_platform(asset_os_arch)
    kyart = resolve_kyart(args.kylinartifacts_dir)

    # GitHub Release asset lookup.
    release = json.loads(gh_rest(GITHUB_API.format(tag=version)))
    assets = {a["name"]: a["url"] for a in release.get("assets", [])}

    os_key, _, raw_arch = asset_os_arch.partition("-")
    asset_arch_key = "x64" if raw_arch == "x86_64" else raw_arch
    libs_name = f"kylin_core-{ver}-{os_key}-{asset_arch_key}.tar.gz"
    models_name = f"kylin_models-{ver}.tar.gz"
    dart_name = f"kylin_ocr-{ver}.tar.gz"
    wanted = ([libs_name] if args.only in (None, "libs") else []) + \
             ([models_name] if args.only in (None, "models") else []) + \
             ([dart_name] if args.only in (None, "dart") else [])
    missing = [n for n in wanted if n not in assets]
    if missing:
        sys.exit(f"error: release {version} is missing assets {missing}; "
                 f"available: {sorted(assets)}")

    # Download into the system temp dir (AGENTS.md: never into the repo tree).
    dl = Path(tempfile.gettempdir()) / "KylinOCR" / "publish" / ver
    dl.mkdir(parents=True, exist_ok=True)
    octet = "application/octet-stream"

    if args.only in (None, "libs"):
        libs_path = dl / libs_name
        print(f"==> downloading {libs_name}")
        libs_path.write_bytes(gh_rest(assets[libs_name], octet))
        publish(kyart, PRODUCT_LIBS, ver, kyart_plat, libs_path)

    if args.only in (None, "models"):
        models_path = dl / models_name
        print(f"==> downloading {models_name}")
        models_path.write_bytes(gh_rest(assets[models_name], octet))
        # The release ships a .sha256 sidecar for the models asset — verify
        # before re-publishing so a truncated download cannot propagate.
        sha_name = f"{models_name}.sha256"
        if sha_name in assets:
            expected = gh_rest(assets[sha_name], octet).decode().strip().split()[0]
            h = hashlib.sha256(models_path.read_bytes()).hexdigest()
            if h != expected:
                sys.exit(f"error: sha256 mismatch for {models_name}: {h} != {expected}")
        publish(kyart, PRODUCT_MODELS, ver, "any", models_path)

    if args.only in (None, "dart"):
        dart_path = dl / dart_name
        print(f"==> downloading {dart_name}")
        dart_path.write_bytes(gh_rest(assets[dart_name], octet))
        publish(kyart, PRODUCT_DART, ver, "any", dart_path)


if __name__ == "__main__":
    main()
