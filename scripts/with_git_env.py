#!/usr/bin/env python3
"""Process-scoped non-interactive Git env and lock-verified dependency readiness.

The env/redaction helpers are shared by the single build entry and the CI
wrapper. Readiness is proven from local bytes only: no KyArt or Git subprocess
is started here.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

GUI_CRED_OPT_OUT = "KYLIN_ALLOW_GUI_CRED"
MANIFEST_NAME = "kylinartifacts.json"
LOCK_NAME = "kylinartifacts.lock"
SLOT_INDEX = ".kyart-store.json"
STORE_ENTRY_PREFIX = "store"
KYART_SUBCOMMANDS = ("install", "pull", "guard", "publish")

LANGUAGE_TOKENS = {
    "rust", "node", "ts", "typescript", "js", "js-lite", "wasm", "dart",
    "flutter", "swift", "kotlin", "java", "cpp", "cplusplus", "c", "objc",
    "objcplusplus", "csharp", "python", "go", "arkts", "data",
}

_URL_USERINFO_RE = re.compile(r"(?i)(https?://)[^/\s:@]+:[^@/\s]+@")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(?P<quote>[\"']?)(?P<key>[A-Z0-9_-]*"
    r"(?:AUTH(?:ORIZATION)?|TOKEN|PASSWORD|SECRET|API[-_]?KEY)"
    r"[A-Z0-9_-]*)(?P=quote)(?P<sep>\s*[:=]\s*)"
    r"(?P<value_quote>[\"']?)"
    r"(?:(?P<scheme>Bearer|Basic|token|oauth)\s+)?"
    r"(?P<value>[^\s,;\"']+)(?P=value_quote)"
)
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(Bearer|Basic|token|oauth)\s+([^\s,;\"']+)")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ContractError(Exception):
    """A fail-closed dependency-bootstrap contract violation."""


def _config_count(env):
    """Git's advertised config count; malformed or negative values fail closed to zero."""
    try:
        return max(0, int(env.get("GIT_CONFIG_COUNT", "0") or 0))
    except (TypeError, ValueError):
        return 0


def non_interactive_git_env(env=None, allow_gui_cred=None):
    """Return a copy of ``env`` with GUI-capable Git credential helpers disabled.

    Existing ``GIT_CONFIG_*`` pairs are preserved verbatim. By default an empty
    highest-priority ``credential.helper`` is appended at the next free index.
    ``KYLIN_ALLOW_GUI_CRED=1`` (or an explicit ``allow_gui_cred=True``) is the
    private-mirror opt-out: it only removes static empty helpers; real config
    pairs, including token-bearing ``url.*.insteadOf`` entries, are retained.
    """
    base = dict(os.environ if env is None else env)
    base["GIT_TERMINAL_PROMPT"] = "0"
    if allow_gui_cred is None:
        allow_gui_cred = base.get(GUI_CRED_OPT_OUT) == "1"
    count = _config_count(base)
    if allow_gui_cred:
        kept = []
        for i in range(count):
            key = base.get("GIT_CONFIG_KEY_%d" % i)
            value = base.get("GIT_CONFIG_VALUE_%d" % i, "")
            if key == "credential.helper" and value == "":
                continue
            kept.append((key, value))
        for i in range(count):
            base.pop("GIT_CONFIG_KEY_%d" % i, None)
            base.pop("GIT_CONFIG_VALUE_%d" % i, None)
        for i, (key, value) in enumerate(kept):
            base["GIT_CONFIG_KEY_%d" % i] = key
            base["GIT_CONFIG_VALUE_%d" % i] = value
        base["GIT_CONFIG_COUNT"] = str(len(kept))
        return base
    base["GIT_CONFIG_KEY_%d" % count] = "credential.helper"
    base["GIT_CONFIG_VALUE_%d" % count] = ""
    base["GIT_CONFIG_COUNT"] = str(count + 1)
    return base


def _redact_secret_assignment(match):
    quote = match.group("quote")
    value_quote = match.group("value_quote")
    scheme = match.group("scheme")
    prefix = (scheme + " ") if scheme else ""
    return "%s%s%s%s%s%s***%s" % (
        quote, match.group("key"), quote, match.group("sep"), value_quote,
        prefix, value_quote,
    )


def redact_process_output(text, limit=400):
    """Mask URL userinfo and secret-shaped assignments/schemes before logging."""
    value = str(text or "")
    value = _URL_USERINFO_RE.sub(r"\1***@", value)
    value = _SECRET_ASSIGNMENT_RE.sub(_redact_secret_assignment, value)
    value = _AUTH_SCHEME_RE.sub(r"\1 ***", value)
    try:
        size = max(0, int(limit))
    except (TypeError, ValueError):
        size = 400
    return value[-size:] if size else ""


def host_key(system=None):
    import platform
    system = (system or platform.system()).lower()
    if system == "darwin":
        return "darwin"
    if system == "windows":
        return "windows"
    return "linux"


def platform_system():
    import platform
    return platform.system()


def host_native(system=None, machine=None):
    """Host-native proof slug; arch is pinned by the fleet matrix, not inferred."""
    import platform
    key = host_key(system)
    machine = (machine or platform.machine()).lower()
    if key == "darwin":
        return "darwin-" + ("arm64" if machine in ("arm64", "aarch64") else "x64")
    if key == "windows":
        return "windows-x64"
    # Linux has arm64 runners too; keep this identical to build.py::host_native
    # so readiness proof and build/publish slots cannot disagree.
    return "linux-arm64" if machine in ("arm64", "aarch64") else "linux-x64"


def _load_json_object(path):
    """Parsed object, or None when absent, unreadable, or not a JSON object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _valid_sha256(value):
    return isinstance(value, str) and bool(_SHA256_RE.match(value.lower()))


def kyart_store_root(environ=None):
    """Mirror KyArt's store_root() without invoking KyArt or Git."""
    environ = os.environ if environ is None else environ
    configured = str(environ.get("KYLIN_ARTIFACTS_STORE", "")).strip()
    if configured:
        return Path(os.path.abspath(os.path.expanduser(configured)))
    if os.name == "nt":
        base = environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "kylin" / "kylinartifacts-store"
    base = environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "kylin" / "kylinartifacts-store"


def _slot_language(slot):
    first = str(slot or "").split("-", 1)[0]
    return first if first in LANGUAGE_TOKENS else None


def _first_file(path, skip_index=False):
    """First real file below ``path``; index files never count as payload bytes."""
    path = Path(path)
    if path.is_file():
        return path
    if not path.is_dir():
        return None
    for child in sorted(path.iterdir(), key=lambda p: p.name):
        if skip_index and child.name == SLOT_INDEX:
            continue
        found = _first_file(child, skip_index=skip_index)
        if found is not None:
            return found
    return None


def _platform_slot_paths(entry_dir, slot):
    """Slot-specific byte locations; shared by presence and provenance checks."""
    entry_dir = Path(entry_dir)
    slot = str(slot)
    target_os, _, arch = slot.partition("-")
    candidates = [entry_dir / slot, entry_dir / "lib" / slot,
                  entry_dir / "bin" / slot]
    if arch:
        candidates.append(entry_dir / "lib" / target_os / arch)
    return candidates


def _slot_present(entry_dir, slot):
    """Real non-index bytes are required; an index file alone proves no slot."""
    entry_dir = Path(entry_dir)
    lang = _slot_language(slot)
    candidates = [entry_dir / lang] if lang else _platform_slot_paths(entry_dir, slot)
    for candidate in candidates:
        if _first_file(candidate, skip_index=True) is not None:
            return True
    return False


def _slot_anchor(entry_dir, slot):
    """A real payload file for provenance; index files are always skipped."""
    entry_dir = Path(entry_dir)
    lang = _slot_language(slot)
    if lang:
        return _first_file(entry_dir / lang, skip_index=True)
    for candidate in _platform_slot_paths(entry_dir, slot):
        found = _first_file(candidate, skip_index=True)
        if found is not None:
            return found
    return None


def _vendor_link_proves_entry(link_path, entry_dir, slots):
    """A symlink/junction target or an inode-identical hardlink mirror."""
    link_path, entry_dir = Path(link_path), Path(entry_dir)
    if not os.path.lexists(link_path) or not entry_dir.is_dir():
        return False
    if os.path.islink(link_path):
        return (os.path.normcase(os.path.realpath(link_path))
                == os.path.normcase(os.path.realpath(entry_dir)))
    if not link_path.is_dir():
        return False
    for slot in slots:
        anchor = _slot_anchor(entry_dir, slot)
        if anchor is None:
            return False
        mirror = link_path / anchor.relative_to(entry_dir)
        try:
            if not mirror.is_file() or not os.path.samestat(os.stat(anchor),
                                                             os.stat(mirror)):
                return False
        except OSError:
            return False
    return True


def _store_entry_dir(store_root, store_entry, product, version):
    parts = [p for p in str(store_entry or "").replace("\\", "/").split("/") if p]
    if parts != [STORE_ENTRY_PREFIX, product, version]:
        return None
    return Path(store_root).joinpath(*parts)


def _dependency_list(document, key, label):
    """Explicit null/malformed values fail closed; an absent key is empty."""
    if key not in document:
        return []
    value = document.get(key)
    if not isinstance(value, list):
        raise ContractError("malformed or unreadable %s %s" % (label, key))
    if any(not isinstance(item, dict) for item in value):
        raise ContractError("malformed %s %s entry" % (label, key))
    return value


def dependency_readiness(manifest_path=None, lock_path=None, host=None, store=None,
                         repo_root=None, environ=None):
    """(ready, reason) — prove the committed lock from local bytes only.

    No KyArt or Git process is started here. An absent manifest genuinely
    declares no dependencies (vacuous ready); malformed declarations, explicit
    nulls, a lock without a manifest, or an unproven store/vendor tree are
    always unready.
    """
    manifest_path = Path(manifest_path) if manifest_path is not None else Path(MANIFEST_NAME)
    lock_path = Path(lock_path) if lock_path is not None else Path(LOCK_NAME)
    root = Path(repo_root) if repo_root is not None else Path.cwd()
    if not manifest_path.is_file():
        if lock_path.is_file():
            return False, "kylinartifacts lock exists without a manifest"
        return True, "no KylinArtifacts dependencies declared"
    manifest = _load_json_object(manifest_path)
    if manifest is None:
        return False, "malformed or unreadable kylinartifacts manifest"
    try:
        declared = _dependency_list(manifest, "dependencies", "manifest")
        for dep in declared:
            if "version" in dep and (not isinstance(dep["version"], str)
                                     or not dep["version"].strip()):
                raise ContractError("malformed manifest dependency version")
            if "link" in dep and (not isinstance(dep["link"], str)
                                  or not dep["link"].strip()):
                raise ContractError("malformed manifest dependency link")
    except ContractError as exc:
        return False, str(exc)

    lock_exists = lock_path.is_file()
    locked = _load_json_object(lock_path) if lock_exists else None
    if not declared:
        if lock_exists and locked is None:
            return False, "malformed or unreadable kylinartifacts lock"
        try:
            lock_entries = _dependency_list(locked or {}, "dependencies", "lock")
        except ContractError as exc:
            return False, str(exc)
        if lock_entries:
            return False, "kylinartifacts lock declares dependencies but the manifest does not"
        return True, "no KylinArtifacts dependencies declared"
    if locked is None:
        return False, "malformed or unreadable kylinartifacts lock"
    if locked.get("schema_version") != "2.0.0":
        return False, "malformed kylinartifacts lock schema_version"
    try:
        lock_entries = _dependency_list(locked, "dependencies", "lock")
        resolved = _dependency_list(locked, "resolved", "lock")
    except ContractError as exc:
        return False, str(exc)
    if not lock_entries:
        return False, "kylinartifacts lock has no dependency entries"

    locked_by = {}
    for entry in lock_entries:
        product = entry.get("product")
        if isinstance(product, str) and product:
            locked_by.setdefault(product, entry)
    host = host or host_native()
    store_root = Path(store) if store is not None else kyart_store_root(environ)
    for dep in declared:
        product = dep.get("product")
        if not isinstance(product, str) or not product.strip():
            return False, "kylinartifacts manifest has a dependency with no product"
        product = product.strip()
        entry = locked_by.get(product)
        if not entry:
            return False, "%s: the lock has no entry" % product
        version = entry.get("version")
        if not isinstance(version, str) or not version.strip():
            return False, "%s: the lock entry has no version" % product
        version = version.strip()
        declared_version = dep.get("version")
        if declared_version is not None and declared_version.strip() != version:
            return False, "%s: manifest pins %s but lock holds %s" % (
                product, declared_version, version)
        platforms = entry.get("platforms")
        if not isinstance(platforms, dict):
            return False, "%s: the lock has no proof for %s" % (product, host)
        proof = platforms.get(host)
        if not isinstance(proof, dict):
            return False, "%s: the lock has no proof for %s" % (product, host)
        slots_value = proof.get("slots")
        if not isinstance(slots_value, list) or not slots_value:
            return False, "%s: the proof for %s has no slots" % (product, host)
        slots = []
        for slot in slots_value:
            if not isinstance(slot, str) or not slot:
                return False, "%s: the proof for %s has a malformed slot" % (product, host)
            slots.append(slot)
        if "proof_slot" not in proof:
            proof_slot = host
        else:
            proof_slot = proof["proof_slot"]
            if not isinstance(proof_slot, str) or not proof_slot:
                return False, "%s: the proof for %s has a malformed proof_slot" % (
                    product, host)
        locked_sha = proof.get("sha256")
        if not _valid_sha256(locked_sha):
            return False, "%s: the proof for %s has no sha256" % (product, host)
        default_entry = "%s/%s/%s" % (STORE_ENTRY_PREFIX, product, version)
        store_entry = entry.get("store_entry", default_entry)
        if not isinstance(store_entry, str) or not store_entry.strip():
            return False, "%s: store_entry is not store/<product>/<version>" % product
        entry_dir = _store_entry_dir(store_root, store_entry, product, version)
        if entry_dir is None:
            return False, "%s: store_entry is not store/<product>/<version>" % product
        if not entry_dir.is_dir():
            return False, "%s: store entry missing" % product
        index_document = _load_json_object(entry_dir / SLOT_INDEX)
        index = index_document.get("slots") if index_document is not None else None
        if not isinstance(index, dict) or not index:
            return False, "%s: no usable %s in %s" % (product, SLOT_INDEX, entry_dir)
        missing_index = sorted(set(slots) - set(index))
        if missing_index:
            return False, "%s: store index lacks locked slot(s) %s" % (
                product, ", ".join(missing_index))
        if proof_slot not in index:
            return False, "%s: store index lacks declared proof slot %s" % (
                product, proof_slot)
        host_proof = index.get(proof_slot)
        index_sha = (host_proof.get("sha256") if isinstance(host_proof, dict) else None)
        index_sha = index_sha.lower() if _valid_sha256(index_sha) else ""
        if index_sha != locked_sha.lower():
            return False, "%s: store sha256 does not match lock for %s" % (
                product, proof_slot)
        missing_bytes = [slot for slot in slots if not _slot_present(entry_dir, slot)]
        if missing_bytes:
            return False, "%s: store bytes missing for slot(s) %s" % (
                product, ", ".join(missing_bytes))
        for asset in resolved:
            slot = asset.get("platform")
            if not isinstance(slot, str) or not slot:
                return False, "%s: malformed resolved asset slot" % product
            asset_sha = asset.get("sha256")
            if not _valid_sha256(asset_sha):
                return False, "%s: malformed resolved asset sha256" % product
            asset_proof = index.get(slot)
            indexed_sha = (asset_proof.get("sha256")
                           if isinstance(asset_proof, dict) else None)
            indexed_sha = indexed_sha.lower() if _valid_sha256(indexed_sha) else ""
            if indexed_sha != asset_sha.lower():
                return False, "%s: store index does not prove locked slot %s" % (
                    product, slot)
        link_value = entry.get("link", dep.get("link"))
        if not isinstance(link_value, str) or not link_value.strip():
            return False, "%s: the lock records no vendor link" % product
        link_path = Path(link_value)
        if not link_path.is_absolute():
            link_path = root / link_path
        if not os.path.lexists(link_path):
            return False, "%s: vendor link missing" % product
        if not _vendor_link_proves_entry(link_path, entry_dir, slots):
            return False, "%s: vendor link does not resolve to the locked store entry" % product
    return True, "ready"


def dependency_action(force_install=False, skip_install=False, **readiness_kwargs):
    """(action, reason) — fail closed on conflict, skip only on explicit/proven ready."""
    if force_install and skip_install:
        raise ContractError("--force-install and --skip-install are mutually exclusive")
    if skip_install:
        return "skip", "--skip-install (hard override, no readiness gate)"
    if force_install:
        return "install", "--force-install (restore even when ready)"
    ready, reason = dependency_readiness(**readiness_kwargs)
    return ("skip" if ready else "install"), reason


def main():
    argv = sys.argv[1:]
    if not argv:
        sys.exit("usage: with_git_env.py <command> [args...]")
    result = subprocess.run(
        argv, check=False, env=non_interactive_git_env(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace")
    if result.stdout:
        sys.stdout.write(redact_process_output(result.stdout, limit=1000000))
        sys.stdout.flush()
    if result.stderr:
        sys.stderr.write(redact_process_output(result.stderr, limit=1000000))
        sys.stderr.flush()
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
