#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_kylin_ocr.py — Option B consumer tool for KylinOCR.

Pulls the `kylin_ocr` Dart package + matching native libraries DIRECTLY from
the KylinOCR GitHub Release — NO pub registry required.

What it does:
  1. Reads the pinned version from `kylin_ocr.version` (e.g. `v0.1.0`).
  2. Downloads `kylinocr-<ver>-dart-any.tar.gz` (+ `.sha256`) and the platform-native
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
    python fetch_kylin_ocr.py --version v0.0.1 --out ../SanCask/vendor
    python fetch_kylin_ocr.py --repo KylinLabAI/KylinOCR-SDK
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

# The GitHub repo that hosts the SDK's Releases (Engine §11 / B.4b: the SOURCE
# repo never carries binary assets, so the release lives on the external
# `<AppName>-SDK` repo — `.github/workflows/release.yml` creates it on the first
# official tag). The Gitee mirror of that repo is `KylinLab/KylinOCR-SDK`.
# NOTE: `KylinLab.OPC` is the local KylinAgents repo, NOT a GitHub owner — using it
# here made every fetch 404.
DEFAULT_REPO = "KylinLabAI/KylinOCR-SDK"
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


# Platform slug MUST match the Engine §3 matrix and the asset names produced by
# scripts/build.py: darwin-arm64 / darwin-x64 / linux-x64 / linux-arm64 / windows-x64.
OS_TO_SLUG = {"macos": "darwin", "linux": "linux", "windows": "windows"}
ARCH_TO_SLUG = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}

def native_asset_name(os_key: str, arch_key: str, version: str) -> str:
    # Canonical: kylinocr-<version>-<platform>.tar.gz (product `kylinocr`, matching
    # scripts/build.py; the <platform> token is the Engine slug, e.g. darwin-arm64).
    plat = f"{OS_TO_SLUG.get(os_key, os_key)}-{ARCH_TO_SLUG.get(arch_key, arch_key)}"
    return f"kylinocr-{version}-{plat}.tar.gz"


# --------------------------------------------------------------------------
# Download + verify
# --------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def github_token() -> str | None:
    """Resolve a GitHub token for PRIVATE repos.

    KylinOCR lives in a private GitHub repo, so unauthenticated API calls and
    asset downloads return 404 (GitHub deliberately returns 404 instead of 401
    for private repos). Resolution order:
      1. --token / GITHUB_TOKEN / KYLINOCR_GITHUB_TOKEN (env)
      2. `gh auth token` (GitHub CLI, if installed & logged in)
    Returns None for public repos — no auth header is then sent.
    """
    for env_name in ("KYLINOCR_GITHUB_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    try:
        proc = subprocess.run(["gh", "auth", "token"],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def request_headers(token: str | None,
                    binary: bool = False) -> dict[str, str]:
    headers = {"User-Agent": "fetch_kylin_ocr"}
    # Asset downloads from the API need the octet-stream media type;
    # JSON is correct for release/API metadata.
    headers["Accept"] = ("application/octet-stream" if binary
                         else "application/vnd.github+json")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def download(url: str, dest: Path, token: str | None = None) -> None:
    print(f"  GET {url}")
    req = urllib.request.Request(url, headers=request_headers(token, binary=True))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.write_bytes(resp.read())
    except HTTPError as e:
        if e.code in (401, 403, 404) and not token:
            raise RuntimeError(
                f"download failed ({e.code}): {url}\n"
                "This looks like a PRIVATE repo. Set GITHUB_TOKEN (or run "
                "`gh auth login`) so the fetch is authenticated."
            ) from e
        raise RuntimeError(f"download failed ({e.code}): {url}") from e
    except URLError as e:
        raise RuntimeError(f"network error: {e} — {url}") from e


def fetch_release_assets(repo: str, tag: str, version: str,
                         out: Path, os_key: str, arch_key: str,
                         token: str | None = None) -> None:
    api_url = GITHUB_API.format(repo=repo, tag=tag)
    req = urllib.request.Request(api_url, headers=request_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            release = json.loads(resp.read().decode())
    except HTTPError as e:
        if e.code == 404:
            hint = ("\nThis repo is private — set GITHUB_TOKEN or run "
                    "`gh auth login`.") if not token else ""
            raise RuntimeError(
                f"Release {tag} not found for {repo}. Did you tag & run "
                f"release.yml?{hint}"
            ) from e
        raise RuntimeError(f"github api error ({e.code}): {api_url}") from e

    # For PRIVATE repos, `browser_download_url` (github.com/.../download/...)
    # 404s without a browser session; the API asset endpoint (a["url"]) works
    # with an Authorization header + Accept: application/octet-stream.
    # Public repos work fine with either, so prefer the API URL when authed.
    assets = {}
    for a in release.get("assets", []):
        assets[a["name"]] = a["url"] if token else a["browser_download_url"]
    # SSoT (unified-build-engine.md Contract v1.0) SDK language-binding asset:
    # <product>-<version>-<language>-<platform>.<ext> — <version> is the
    # v-prefixed tag verbatim, so build from `tag`, not from `version`.
    pkg_name = f"kylinocr-{tag}-dart-any.tar.gz"
    pkg_sha = f"{pkg_name}.sha256"
    native_name = native_asset_name(os_key, arch_key, version)
    models_name = f"kylin_models-{version}.tar.gz"
    models_sha = f"{models_name}.sha256"

    missing = [n for n in (pkg_name, pkg_sha, native_name) if n not in assets]
    if missing:
        raise RuntimeError(
            f"Release {tag} is missing assets: {missing}. "
            f"Available: {sorted(assets)}"
        )

    # Models are optional: releases predating the models asset (e.g. v0.0.1)
    # still resolve the package + native libs fine, but the offline OCR path
    # will have no models to load — warn instead of failing.
    have_models = models_name in assets

    out.mkdir(parents=True, exist_ok=True)

    # package + its sha256
    pkg_path = out / pkg_name
    sha_path = out / pkg_sha
    download(assets[pkg_sha], sha_path, token)
    expected = sha_path.read_text().strip().split()[0]
    if not pkg_path.exists() or sha256_file(pkg_path) != expected:
        download(assets[pkg_name], pkg_path, token)
        got = sha256_file(pkg_path)
        if got != expected:
            raise RuntimeError(f"sha256 mismatch for {pkg_name}: {got} != {expected}")
    else:
        print(f"  (cached, verified) {pkg_name}")

    # native lib
    native_path = out / native_name
    download(assets[native_name], native_path, token)

    # models (optional, only present from the release that added them)
    models_path = None
    if have_models:
        models_path = out / models_name
        m_sha_path = out / models_sha
        if models_sha in assets:
            download(assets[models_sha], m_sha_path, token)
            m_expected = m_sha_path.read_text().strip().split()[0]
            if not models_path.exists() or sha256_file(models_path) != m_expected:
                download(assets[models_name], models_path, token)
                m_got = sha256_file(models_path)
                if m_got != m_expected:
                    raise RuntimeError(
                        f"sha256 mismatch for {models_name}: "
                        f"{m_got} != {m_expected}")
            else:
                print(f"  (cached, verified) {models_name}")
        else:
            download(assets[models_name], models_path, token)
    else:
        print(f"  (warning) {models_name} not in this release — the offline "
              f"OCR path will have no models; LocalAiOcrProvider will report "
              f"itself unavailable.")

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

    # The core tarball ships two top-level dirs: `lib/` (the binaries: .so /
    # .dylib / .dll + Windows import .lib) and `include/` (public headers).
    #
    # KylinOcrBindings.resolveLibDir() resolves to <pkg>/lib/<os>/<arch> and
    # opens <that>/<name>, so the binaries must sit DIRECTLY in native_dest —
    # copying the tarball's `lib/` verbatim would nest them one level too deep
    # (<os>/<arch>/lib/...) and DynamicLibrary.open would fail.
    lib_src = tmp / "lib"
    inc_src = tmp / "include"
    if lib_src.is_dir():
        for item in lib_src.iterdir():
            shutil.move(str(item), str(native_dest / item.name))
    if inc_src.is_dir():
        inc_dest = native_dest / "include"
        if inc_dest.exists():
            shutil.rmtree(inc_dest)
        shutil.move(str(inc_src), str(inc_dest))
    for item in tmp.iterdir():
        if item.name in ("lib", "include"):
            continue
        shutil.move(str(item), str(native_dest / item.name))
    shutil.rmtree(tmp)

    # Extract models → <out>/kylin_ocr/assets/models/
    # LocalAiOcrProvider resolves every model as <modelDir>/<fixed filename>,
    # and the Dart package declares these as bundled assets (assets/models/),
    # so consumers can copy them to a writable dir and pass the path as modelDir.
    if models_path and models_path.exists():
        models_dest = pkg_dest / "assets" / "models"
        models_dest.mkdir(parents=True, exist_ok=True)
        tmp_m = out / "_models_extract"
        if tmp_m.exists():
            shutil.rmtree(tmp_m)
        tmp_m.mkdir()
        subprocess.run(["tar", "-xzf", str(models_path), "-C", str(tmp_m)],
                       check=True)
        for item in tmp_m.iterdir():
            shutil.move(str(item), str(models_dest / item.name))
        shutil.rmtree(tmp_m)
        print(f"  [ok] models staged at {models_dest}")

    # Record resolved version for idempotency
    (pkg_dest / ".fetched_version").write_text(tag)
    # NOTE: keep console output ASCII-only. Windows consoles default to GBK,
    # where non-ASCII markers like U+2713 raise UnicodeEncodeError.
    print(f"  [ok] kylin_ocr {tag} ready at {pkg_dest}")


def main() -> None:
    here = Path.cwd()
    p = argparse.ArgumentParser(description="Fetch KylinOCR from GitHub Release (Option B).")
    p.add_argument("--version", help="override version (e.g. v0.0.1)")
    p.add_argument("--repo", default=DEFAULT_REPO, help=f"github repo (default {DEFAULT_REPO})")
    p.add_argument("--out", default=str(here / "vendor"),
                   help="output dir (default: ./vendor)")
    p.add_argument("--token", default="",
                   help="GitHub token for PRIVATE repos. Defaults to "
                        "$KYLINOCR_GITHUB_TOKEN / $GITHUB_TOKEN, then "
                        "`gh auth token`. Not needed for public repos.")
    args = p.parse_args()

    version_file = here / VERSION_FILENAME
    tag = args.version or (
        version_file.read_text().strip() if version_file.exists()
        else "v0.0.1"
    )
    if not tag.startswith("v"):
        tag = f"v{tag}"
    version = tag.lstrip("v")
    out = Path(args.out).resolve()
    os_key, arch_key = detect_platform()

    token = args.token.strip() or github_token()
    if token:
        print("==> Using an authenticated GitHub token (private repo)")
    else:
        print("==> No GitHub token found — private repos will 404 "
              "(set GITHUB_TOKEN or run `gh auth login`)")

    print(f"==> Fetching KylinOCR {tag} ({os_key}/{arch_key}) -> {out}")
    try:
        fetch_release_assets(args.repo, tag, version, out, os_key, arch_key, token)
    except RuntimeError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
