#!/usr/bin/env python3
"""Pull the KylinMask C/C++ SDK from KylinArtifacts into dist/kylinmask/.

Replaces the sibling-KylinMask-checkout flow (kylinartifacts-adoption-plan.md
§P4): the pulled tarball provides the exact KYLINMASK_ROOT layout the CMake
files expect — include/kylinmask.h + include/kylinmask.hpp + lib/ with the
kylinmask library — so afterwards:

  cmake .. -DKYLINMASK_ROOT=<repo>/dist/kylinmask ...

The version is pinned here (PINNED_VERSION) so builds are reproducible;
upgrade by bumping the constant and re-running this script. The tarball is
sha256-verified against the Gitee manifest by the kyart.py tooling.

Usage (from repo root):
  python scripts/pull-kylinmask.py [--version 1.2.0]

Env:
  KYLIN_OPC_DIR   workspace anchor pointing at the KylinLab.OPC checkout
"""

from __future__ import annotations

import argparse
import os
import platform as _platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "dist" / "kylinmask"

# Pinned kylinmask artifact version (keep in sync with the release tag the
# Rust consumers pin; see kylinartifacts-adoption-plan.md §P4).
PINNED_VERSION = "1.2.0"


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


def host_platform() -> str:
    machine = _platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64"
    if sys.platform.startswith("win"):
        return f"windows-{arch}"
    if sys.platform == "darwin":
        return f"darwin-{arch}"
    return f"linux-{arch}"


def main():
    parser = argparse.ArgumentParser(
        description="Pull the KylinMask SDK from KylinArtifacts into dist/kylinmask/.")
    parser.add_argument("--version", default=PINNED_VERSION,
                        help=f"artifact version (default: {PINNED_VERSION})")
    parser.add_argument("--platform", default=None, metavar="OS-ARCH",
                        help="KylinArtifacts platform (e.g. windows-amd64); "
                             "default: current host")
    parser.add_argument("--kylinartifacts-dir", default=None,
                        help="explicit path to the KylinArtifacts checkout")
    args = parser.parse_args()

    kyart = resolve_kyart(args.kylinartifacts_dir)
    plat = args.platform or host_platform()

    out = Path(tempfile.mkdtemp(prefix="kylinocr-kylinmask-"))
    cmd = [sys.executable, str(kyart), "pull", "--product", "kylinmask",
           "--platform", plat, "--version", args.version, "--out", str(out)]
    print(f"==> {' '.join(cmd)}")
    if subprocess.run(cmd).returncode != 0:
        sys.exit(f"error: pull failed for kylinmask {args.version} ({plat})")
    tarballs = sorted(out.glob("*.tar.gz"))
    if len(tarballs) != 1:
        sys.exit(f"error: expected exactly one tarball, got {tarballs}")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    with tarfile.open(tarballs[0]) as tf:
        tf.extractall(OUT, filter="data")

    # KYLINMASK_ROOT sanity: CMake locates include/kylinmask.hpp + lib/kylinmask.
    for rel in ("include/kylinmask.h", "include/kylinmask.hpp", "lib"):
        if not (OUT / rel).exists():
            sys.exit(f"error: pulled artifact missing {rel}")
    print(f"==> vendored kylinmask {args.version} ({plat}) at {OUT}")
    print(f"==> next: cmake -DKYLINMASK_ROOT={OUT} ...")


if __name__ == "__main__":
    main()
