#!/usr/bin/env python3
"""Consume the published KylinMask binary package for KylinOCR (one-way dep).

KylinOCR -> KylinMask is a one-way BINARY dependency: the C++ unified logger
(`core/local/common/src/kylin_log.cpp`) links the published KylinMask cdylib for
sink-level redaction. This wrapper is the only place the product name is
hard-coded; it resolves `kyart` (artifact-cli) and runs `kyart install`, which
reads the committed `kylinartifacts.json`, pulls + sha256-verifies the package
from KylinArtifacts and links it at `vendor/kylinmask/` — never a git clone of
the KylinArtifacts repo, never a hand-copied binary, never source.

Run from anywhere (the repo root is derived from THIS file, then used as the CWD):
    python3 scripts/pull-kylinmask.py            # dev: pull + link + write the lock
    python3 scripts/pull-kylinmask.py --frozen    # single-platform CI: strict, lock-pinned

After a successful run the package is linked at `vendor/kylinmask/` and the build
discovers that app-owned link directly (or takes an explicit `--kylinmask-dir` build
argument). No module-location environment variable is required. Absent package ⇒
the native core cannot be built: `scripts/build.py` logs a skip locally and FAILS
under `--strict`, because the core is a declared deliverable.

Credentials (the store is private; `kyart` reads these env names, not the secret
names): `GITHUB_TOKEN` authenticates the GitHub-mirror release-asset download,
`GITEE_TOKEN` authenticates the Gitee primary's `manifest.json` read. CI passes them
by mapping the declared Woodpecker secrets in the step's own command
(`export GITHUB_TOKEN="$GH_CI_PUBLIC_TOKEN"` / `GITEE_TOKEN="$GITEE_RELEASE_TOKEN"`);
a developer relies on `gh auth login` + the git credential store.

Copied from the consume-kylin-sdk skill helper (`scripts/pull_kylin_sdk.py`), with
these deliberate deltas, recorded here so a re-copy does not silently revert them:
  1. repo root from `Path(__file__).resolve().parents[1]` (+ `os.chdir`) instead of
     `Path.cwd()` — kyart resolves the manifest/lock/link relative to its CWD, so
     running this from a subdirectory must not scatter files there;
  2. the auto-provisioned tooling cache is `build/.cache/kylinartifacts` (the single
     artifact root / the location `scripts/build.py` already provisions into) rather
     than the helper's `<repo>/.cache`;
  3. `KYLINARTIFACTS_REPO` is the Gitee PRIMARY (this fleet's store of record, whose
     `manifest.json` is authoritative) instead of the helper's GitHub mirror, matching
     `scripts/build.py`'s own provisioning default; a caller points elsewhere with
     `--kylinartifacts-dir` / `KYLINARTIFACTS_DIR`;
  4. the helper's `--product` / `--version` flags and its `env_var_for()` are dropped:
     this wrapper exists for exactly ONE product, pinned at the top of this file (the
     skill's "the only place the product is hard-coded"), and the app-owned link path
     is printed so the build can verify it. The VERSION is deliberately NOT decided
     here: it comes from the committed `kylinartifacts.json`, where an absent field
     means the latest published release.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
from with_git_env import (  # noqa: E402 — TODO-027 scoped non-interactive bootstrap
    ContractError,
    LOCK_NAME,
    MANIFEST_NAME,
    dependency_action,
    host_native,
    non_interactive_git_env,
    redact_process_output,
)

# The central store's Gitee checkout is the fleet primary; a caller that wants
# another mirror passes --kylinartifacts-dir or sets KYLINARTIFACTS_DIR.
KYLINARTIFACTS_REPO = "https://gitee.com/KylinLab/KylinArtifacts.git"
MANIFEST_SCHEMA_VERSION = "1.0.0"

PRODUCT = "kylinmask"
# None => "latest published": this helper never decides a version. The pin (if any)
# belongs to the committed kylinartifacts.json — an absent `version` field means the
# latest published release, resolved by kyart from the remote manifest and recorded
# in kylinartifacts.lock. A hardcoded default here once silently froze the repo on
# v0.1.0-rc1 and broke every build after the store reset; do not reintroduce one.
VERSION = None
LINK_DIR = Path("vendor") / "kylinmask"
REPO_ROOT = SCRIPTS_DIR.parent
LOCK_LABEL = "kylinocr " + LOCK_NAME
_URL_USERINFO_RE = re.compile(r"(?i)(https?://)[^/\s:@]+:[^@/\s]+@")


def log(msg):
    print("[pull-kylinmask] " + str(msg), file=sys.stderr)


def _failure_log_path(name):
    """System-temp failure artifact; never inside the repository tree."""
    path = (Path(tempfile.gettempdir()) / "kylinocr" / "bootstrap-logs"
            / ("%s.log" % name))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _write_failure_log(name, command, reason, detail, returncode):
    path = _failure_log_path(name)
    safe = redact_process_output(detail or "", limit=1000000)
    allow_gui = os.environ.get("KYLIN_ALLOW_GUI_CRED") == "1"
    credential = ("gui_cred_helper=opt-out (KYLIN_ALLOW_GUI_CRED=1; only static "
                  "empty helpers removed)" if allow_gui else
                  "gui_cred_helper=disabled (empty credential.helper)")
    path.write_text(
        "[command] %s\n[decision] %s\n[credential] %s\n[diagnostic] %s\n[outcome] exit=%s\n"
        % (command, reason, credential, safe or "no diagnostic", returncode),
        encoding="utf-8")
    return path


def readiness_kwargs():
    """Proof inputs anchored at REPO_ROOT, never at the caller's cwd."""
    return {
        "manifest_path": REPO_ROOT / MANIFEST_NAME,
        "lock_path": REPO_ROOT / LOCK_NAME,
        "repo_root": REPO_ROOT,
        "host": host_native(),
    }


def resolve_kyart(explicit_dir, repo_root):
    candidates = []
    if explicit_dir:
        candidates.append(Path(explicit_dir))
    env = os.environ.get("KYLINARTIFACTS_DIR", "").strip()
    if env:
        candidates.append(Path(env))
    opc = os.environ.get("KYLIN_OPC_DIR", "").strip()
    if opc:
        candidates.append(Path(opc) / "KylinArtifacts")
    for base in candidates:
        cli = base / "scripts" / "kyart.py"
        if cli.is_file():
            return cli
    # Delta 2 vs the skill helper: the single artifact root, not `<repo>/.cache/…`.
    dest = repo_root / "build" / ".cache" / "kylinartifacts"
    cli = dest / "scripts" / "kyart.py"
    if cli.is_file():
        return cli
    if not shutil.which("git"):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    log("provisioning KylinArtifacts tooling -> %s" % dest)
    if _URL_USERINFO_RE.search(KYLINARTIFACTS_REPO):
        log("ERROR: KylinArtifacts repository URL carries embedded credentials; "
            "use GIT_CONFIG_* injection (URL suppressed)")
        return None
    r = subprocess.run(
        ["git", "clone", "--depth", "1", KYLINARTIFACTS_REPO, str(dest)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, env=non_interactive_git_env())
    if r.returncode != 0:
        detail = redact_process_output((r.stderr or r.stdout or "").strip(),
                                       limit=1000000)
        path = _write_failure_log(
            "tooling-clone", "git clone KylinArtifacts tooling",
            resolve_kyart.__name__, detail, r.returncode)
        log("git clone failed (sanitized diagnostic: %s)" % path)
        return None
    return cli if cli.is_file() else None


def ensure_manifest(repo_root, product, version):
    path = repo_root / "kylinartifacts.json"
    data = {"schema_version": MANIFEST_SCHEMA_VERSION, "dependencies": []}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            log("WARNING: %s is not valid JSON; leaving it untouched" % path)
            return
        # A valid-JSON-but-not-an-object file (a top-level list, say) must degrade to
        # the same graceful warning as invalid JSON, not crash the pull with an
        # unhandled AttributeError on `data.get`.
        if not isinstance(data, dict):
            log("WARNING: %s does not hold a JSON object; leaving it untouched" % path)
            return
        if not isinstance(data.get("dependencies"), list):
            data["dependencies"] = []
        if "schema_version" not in data:
            data["schema_version"] = MANIFEST_SCHEMA_VERSION
    for d in data["dependencies"]:
        if isinstance(d, dict) and d.get("product") == product:
            # The committed manifest is the source of truth for version / link /
            # languages (R1: the tool resolves the platform, the repo declares the
            # intent). This script must NOT rewrite it: a hardcoded version here
            # silently pins the repo to a release that may not exist — which is
            # exactly what happened when VERSION still said v0.1.0-rc1 after the
            # store was reset, failing every build.
            log("keeping the committed declaration for %s in %s" % (product, path))
            return
    # Not declared yet: add it WITHOUT inventing a version, so kyart resolves the
    # latest published release instead of a stale hardcoded pin. The `link` mirrors
    # the committed declaration's shape, so both paths agree on where it lands.
    data["dependencies"].append({"product": product, "link": str(LINK_DIR)})
    rendered = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == rendered:
            return
    except OSError as exc:
        # A read failure here must not crash the pull — fall through to the write,
        # which will surface any real permission problem loudly.
        log("could not re-read %s for the no-op check (%s); rewriting" % (path, exc))
    path.write_text(rendered, encoding="utf-8")
    log("declared %s@%s in %s" % (product, version or "latest", path))


def main():
    ap = argparse.ArgumentParser(description="Consume KylinMask via kyart.")
    ap.add_argument("--kylinartifacts-dir")
    ap.add_argument("--frozen", action="store_true",
                    help="run `kyart install --frozen` (strict, lock-pinned). Use ONLY where "
                         "every run targets the ONE platform the committed lock records — a "
                         "multi-platform fleet must use the default (non-frozen) mode, which "
                         "resolves each host's own arch")
    ap.add_argument("--force-install", action="store_true",
                    help="restore the locked dependency closure even when the local tree is ready")
    ap.add_argument("--skip-install", action="store_true",
                    help="hard-skip dependency restore without running the readiness gate "
                         "(mutually exclusive with --force-install)")
    args = ap.parse_args()
    if args.force_install and args.skip_install:
        ap.error("--force-install and --skip-install are mutually exclusive")

    # The repo root is derived from THIS file, never from the current directory:
    # `kyart` resolves the manifest / lock / vendor link relative to its CWD, so a
    # caller running the wrapper from a subdirectory would otherwise write a stray
    # `kylinartifacts.json` there and link the package in the wrong place.
    repo_root = Path(__file__).resolve().parents[1]
    os.chdir(repo_root)

    # Prove the committed lock from local bytes BEFORE resolving KyArt or starting
    # Git. A ready tree prints the explicit skip decision and touches neither.
    try:
        action, reason = dependency_action(args.force_install, args.skip_install,
                                           **readiness_kwargs())
    except ContractError as exc:
        log("ERROR: %s" % exc)
        return 2
    if action == "skip":
        if args.skip_install:
            log("==> --skip-install: kyart install skipped by explicit override "
                "(no readiness gate)")
        else:
            log("==> deps already satisfy %s; skip kyart install (%s)"
                % (LOCK_LABEL, reason))
        return 0
    log("==> restoring from %s with kyart install (%s)" % (LOCK_LABEL, reason))

    ensure_manifest(repo_root, PRODUCT, VERSION)
    kyart = resolve_kyart(args.kylinartifacts_dir, repo_root)
    if kyart is None:
        log("ERROR: KylinArtifacts CLI (kyart) not found. Set --kylinartifacts-dir, "
            "KYLINARTIFACTS_DIR, or KYLIN_OPC_DIR; git is required to auto-provision.")
        return 2

    # `install` reads the committed kylinartifacts.json, resolves the runtime
    # dependency CLOSURE (each package declares its own requirements in its
    # in-package `<product>.json`), pulls + links it into vendor/, and writes the
    # lock. NON-frozen on purpose: a single committed lock records one host
    # platform, so `--frozen` would link THAT platform's binary on every runner
    # (a silently wrong arch rather than an error). Non-frozen resolves each
    # host's own arch and still verifies sha256 (fail-closed, built into kyart).
    if args.frozen:
        cmd = [sys.executable, str(kyart), "install", "--frozen"]
    else:
        cmd = [sys.executable, str(kyart), "install"]
    log("running: " + redact_process_output(" ".join(str(part) for part in cmd)))
    r = subprocess.run(
        cmd, check=False, env=non_interactive_git_env(),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace")
    safe_output = redact_process_output(r.stdout or "", limit=1000000)
    if safe_output:
        sys.stderr.write(safe_output)
        sys.stderr.flush()
    if r.returncode != 0:
        path = _write_failure_log(
            "kyart-install", "kyart install --frozen" if args.frozen else "kyart install",
            reason, safe_output, r.returncode)
        log("ERROR: kyart failed (exit %d; sanitized failure log: %s)"
            % (r.returncode, path))
        return r.returncode

    link = Path(LINK_DIR)
    # The app-owned link is the resolution contract. A caller that materialized a
    # different slice passes --kylinmask-dir to scripts/build.py explicitly.
    log("binary ready at %s — build.py discovers this app-owned link by default" % link)
    print("kylinmask package root: %s" % link.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
