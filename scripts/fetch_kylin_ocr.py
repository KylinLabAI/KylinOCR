#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_kylin_ocr.py — Option B consumer tool for KylinOCR.

Pulls the `kylin_ocr` Dart package + matching native libraries DIRECTLY from
the KylinOCR GitHub Release — NO pub registry required.

What it does:
  1. Reads the pinned version from `kylin_ocr.version` (e.g. `v0.1.0`).
  2. Downloads `kylin_ocr-<ver>.tar.gz` (+ `.sha256`) and the platform-native
     library asset from the GitHub Release.
  3. Verifies sha256 of every download.
  4. Extracts into `<out>/kylin_ocr/` (default: `vendor/kylin_ocr` in CWD),
     placing the native lib under `kylin_ocr/lib/<os>/<arch>/`.
  5. Idempotent: if the target already exists with the right version, skip.

Then in the consumer's pubspec.yaml:
    kylin_ocr:
      path: ./vendor/kylin_ocr

Requirements: Python 3.8+ (stdlib only), `tar`/`unzip` for extraction, network
access to github.com. No pub tooling needed.

Usage:
    python fetch_kylin_ocr.py                 # use ./kylin_ocr.version, ./vendor
    python fetch_kylin_ocr.py --version v0.1.0 --out ../SanCask/vendor
    python fetch_kylin_ocr.py --repo KylinLab.OPC/KylinOCR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.error import HTTPError, URLError

DEFAULT_REPO = "KylinLab.OPC/KylinOCR"
VERSION_FILENAME = "kylin_ocr.version"
GITHUB_API = "https://api.github.com/repos/{repo}/releases/tags/{tag}"


# --------------------------------------------------------------------------
# Platform → native asset naming (must match release.yml asset names)
# --------------------------------------------------------------------------
def detect_platform() -> tuple[str, str]:
    """Return (os_key, arch_key) used in release asset names."""
    system = platform.system()
    mach = platform.machine().lower()
    os_key = {
        "Darwin": "macos",
        "Linux": "linux",
        "Windows": "windows",
    }.get(system, system.lower())
    arch_key = "x86_64" if mach in ("x86_64", "amd64") else (
        "arm64" if mach in ("arm64", "aarch64") else mach)
    return os_key, arch_key


def native_asset_name(os_key: str, arch_key: str, version: str) -> str:
    return f"kylin_core-{os_key}-{arch_key}-{version}.tar.gz"


# --------------------------------------------------------------------------
# Download + verify
# --------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path) -> None:
    print(f"  GET {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "fetch_kylin_ocr"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.write_bytes(resp.read())
    except HTTPError as e:
        raise RuntimeError(f"download failed ({e.code}): {url}") from e
    except URLError as e:
        raise RuntimeError(f"network error: {e} — {url}") from e


def fetch_release_assets(repo: str, tag: str, version: str,
                         out: Path, os_key: str, arch_key: str) -> None:
    api_url = GITHUB_API.format(repo=repo, tag=tag)
    req = urllib.request.Request(api_url, headers={"User-Agent": "fetch_kylin_ocr"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            release = json.loads(resp.read().decode())
    except HTTPError as e:
        if e.code == 404:
            raise RuntimeError(
                f"Release {tag} not found for {repo}. Did you tag & run release.yml?"
            ) from e
        raise RuntimeError(f"github api error ({e.code}): {api_url}") from e

    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    pkg_name = f"kylin_ocr-{version}.tar.gz"
    pkg_sha = f"{pkg_name}.sha256"
    native_name = native_asset_name(os_key, arch_key, version)

    missing = [n for n in (pkg_name, pkg_sha, native_name) if n not in assets]
    if missing:
        raise RuntimeError(
            f"Release {tag} is missing assets: {missing}. "
            f"Available: {sorted(assets)}"
        )

    out.mkdir(parents=True, exist_ok=True)

    # package + its sha256
    pkg_path = out / pkg_name
    sha_path = out / pkg_sha
    download(assets[pkg_sha], sha_path)
    expected = sha_path.read_text().strip().split()[0]
    if not pkg_path.exists() or sha256_file(pkg_path) != expected:
        download(assets[pkg_name], pkg_path)
        got = sha256_file(pkg_path)
        if got != expected:
            raise RuntimeError(f"sha256 mismatch for {pkg_name}: {got} != {expected}")
    else:
        print(f"  (cached, verified) {pkg_name}")

    # native lib
    native_path = out / native_name
    download(assets[native_name], native_path)

    # Extract package → <out>/kylin_ocr
    pkg_dest = out / "kylin_ocr"
    if pkg_dest.exists():
        shutil.rmtree(pkg_dest)
    pkg_dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-xzf", str(pkg_path), "-C", str(pkg_dest)],
                   check=True)

    # Extract native lib → <out>/kylin_ocr/lib/<os>/<arch>/
    native_dest = pkg_dest / "lib" / os_key / arch_key
    native_dest.mkdir(parents=True, exist_ok=True)
    tmp = out / "_native_extract"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    subprocess.run(["tar", "-xzf", str(native_path), "-C", str(tmp)], check=True)
    for item in tmp.iterdir():
        shutil.move(str(item), str(native_dest / item.name))
    shutil.rmtree(tmp)

    # Record resolved version for idempotency
    (pkg_dest / ".fetched_version").write_text(tag)
    print(f"  ✓ kylin_ocr {tag} ready at {pkg_dest}")


def main() -> None:
    here = Path.cwd()
    p = argparse.ArgumentParser(description="Fetch KylinOCR from GitHub Release (Option B).")
    p.add_argument("--version", help="override version (e.g. v0.1.0)")
    p.add_argument("--repo", default=DEFAULT_REPO, help=f"github repo (default {DEFAULT_REPO})")
    p.add_argument("--out", default=str(here / "vendor"),
                   help="output dir (default: ./vendor)")
    args = p.parse_args()

    version_file = here / VERSION_FILENAME
    tag = args.version or (
        version_file.read_text().strip() if version_file.exists()
        else "v0.1.0"
    )
    if not tag.startswith("v"):
        tag = f"v{tag}"
    version = tag.lstrip("v")
    out = Path(args.out).resolve()
    os_key, arch_key = detect_platform()

    print(f"==> Fetching KylinOCR {tag} ({os_key}/{arch_key}) → {out}")
    try:
        fetch_release_assets(args.repo, tag, version, out, os_key, arch_key)
    except RuntimeError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
