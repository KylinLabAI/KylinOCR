#!/usr/bin/env python3
"""Offline regression guard for the iOS simulator CI slice proofs (TODO-040).

Pins the three linked contracts that keep the fail-closed target-arch and shape
coverage audits green without weakening either audit:

1. `kylinartifacts.lock` proves `ios-sim-arm64` and `ios-sim-x64` with canonical
   `kylinmask-v0.1.6-<slug>.slices.tar.gz` filenames and real 64-hex sha256
   digests under the locked dependency's `slices` field;
2. `ci/repo-shape.json` declares the complete `native_sdk_slices` set and keeps
   the eleven time-boxed `binding:*` exemptions intact;
3. every GitHub workflow carries paired `build --platform <slug> --allow-cross
   --strict` and `package --platform <slug> --slices --allow-cross --strict` rows
   for every required slice, and no simulator/emulator slice enters a publish row.

    python3 test/scripts/test_ios_sim_lock_slices.py
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_SLICES = ("ios-sim-arm64", "ios-sim-x64", "android-x64")
SIMULATOR_SLICES = ("ios-sim-arm64", "ios-sim-x64")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BUILD_CMD_RE = re.compile(r"build\s+--platform\s+([a-z0-9-]+)")
PACKAGE_CMD_RE = re.compile(r"package\s+--platform\s+([a-z0-9-]+)\s+--slices")
PUBLISH_CMD_RE = re.compile(r"publish\s+--platform\s+([a-z0-9-]+)")


def _commands(workflow: Path) -> list:
    """Executable `run:` strings from real steps only (no YAML comments)."""
    try:
        import yaml
    except ImportError:
        return []
    try:
        documents = list(yaml.safe_load_all(workflow.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError):
        return []
    out = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("if") in (False, "false", "${{ false }}"):
                return
            for key, value in node.items():
                if key == "steps" and isinstance(value, list):
                    for step in value:
                        if isinstance(step, dict) and isinstance(step.get("run"), str):
                            out.append(step["run"])
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for document in documents:
        walk(document)
    return out


class IOSSimulatorLockSliceTest(unittest.TestCase):
    def test_lock_proves_both_simulator_slices(self):
        lock = json.loads((ROOT / "kylinartifacts.lock").read_text(encoding="utf-8"))
        proofs = {}
        for dep in lock.get("dependencies", []):
            for item in dep.get("slices") or []:
                if isinstance(item, dict) and isinstance(item.get("platform"), str):
                    proofs.setdefault(item["platform"], item)
        for slug in SIMULATOR_SLICES:
            self.assertIn(slug, proofs, "missing lock slice for %s" % slug)
            proof = proofs[slug]
            self.assertEqual(
                proof.get("filename"),
                "kylinmask-v0.1.6-%s.slices.tar.gz" % slug)
            self.assertIsNotNone(
                SHA256_RE.match(str(proof.get("sha256") or "")),
                "invalid sha256 for %s" % slug)

    def test_shape_declares_complete_slices_and_keeps_exemptions(self):
        shape = json.loads((ROOT / "ci" / "repo-shape.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(shape.get("native_sdk_slices") or []),
                         sorted(REQUIRED_SLICES))
        exemptions = shape.get("exemptions") or []
        self.assertEqual(len(exemptions), 11)
        for entry in exemptions:
            self.assertTrue(entry["surface"].startswith("binding:"))
            self.assertEqual(entry.get("owner"), "kylin")
            self.assertEqual(entry.get("expires_at"), "2027-03-31")

    def test_workflows_carry_slice_parity_without_publish_rows(self):
        workflows = [ROOT / ".github" / "workflows" / name
                     for name in ("ci.yml", "release.yml")]
        for workflow in workflows:
            commands = _commands(workflow)
            for slug in REQUIRED_SLICES:
                builds = [c for c in commands
                          if BUILD_CMD_RE.search(c)
                          and BUILD_CMD_RE.search(c).group(1) == slug]
                packages = [c for c in commands
                            if PACKAGE_CMD_RE.search(c)
                            and PACKAGE_CMD_RE.search(c).group(1) == slug]
                self.assertTrue(
                    any("--allow-cross" in c and "--strict" in c for c in builds),
                    "%s: missing build --platform %s --allow-cross --strict"
                    % (workflow.name, slug))
                self.assertTrue(
                    any("--allow-cross" in c and "--strict" in c for c in packages),
                    "%s: missing package --platform %s --slices --allow-cross --strict"
                    % (workflow.name, slug))
                for command in commands:
                    match = PUBLISH_CMD_RE.search(command)
                    self.assertFalse(
                        match and match.group(1) == slug,
                        "%s: simulator/emulator slice %s must never be published"
                        % (workflow.name, slug))


if __name__ == "__main__":
    unittest.main()
