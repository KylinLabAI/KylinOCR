#!/usr/bin/env python3
"""The `-rc` track must CONSUME the store, not only publish to it (TODO-018).

`scripts/README.md` used to record that no stage ran `kyart pull` for
`kylinocr`: every cell proved the locally built candidate, and the path a QA
user actually takes (pull the published asset) was never executed. The fix is a
job after publish; these tests pin its contract so a later edit cannot quietly
turn the consumption stage back into a local-stage run:

1. the job exists, is gated to the `-rc` dispatch, and needs the publish job;
2. it pulls `kylinocr` `linux-x64` through `kyart pull` into a fresh directory;
3. the digest pin comes from the STORE manifest (`scripts/store_pin.py`), not
   from the pulled file;
4. it exports all three `KYLIN_PUBLISHED_*` names and runs the gate with
   `--e2e-langs cpp --strict` AFTER the pull;
5. neither the pull step nor the docs still say the path is unexercised.

Stdlib only, no toolchain, no network:

    python3 test/scripts/test_ci_store_consumption.py
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
README = REPO_ROOT / "scripts" / "README.md"

JOB = "consume-test-package"


def _flat(text):
    """Collapse YAML wrapping so a wrapped shell command reads as one line."""
    return re.sub(r"\s+", " ", text)


def _job_block(text, name):
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line == "  %s:" % name:
            start = index
            break
    if start is None:
        raise AssertionError("job %r is gone from ci.yml" % name)
    end = len(lines)
    for index in range(start + 1, len(lines)):
        # The next 2-space key at this indentation starts another job.
        if re.match(r"^  [a-z][a-z0-9-]*:$", lines[index]):
            end = index
            break
    return "\n".join(lines[start:end])


def _step(block, name):
    """The text of one `- name:` step inside a job block."""
    parts = re.split(r"\n      - ", block)
    for part in parts:
        if ("name: " + name) in part:
            return part
    raise AssertionError("step %r is gone from job %r" % (name, JOB))


class StoreConsumptionJob(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.block = _job_block(self.text, JOB)
        self.flat = _flat(self.block)

    def test_job_runs_only_for_the_rc_dispatch_after_publish(self):
        self.assertIn("needs: [publish-test-package]", self.flat)
        self.assertIn("contains(github.event.inputs.RELEASE_TAG, '-rc')",
                      self.flat)
        self.assertIn("workflow_dispatch", self.flat)

    def test_job_pulls_the_published_core_with_kyart(self):
        self.assertIn('kyart.py" pull --product kylinocr', self.flat)
        self.assertIn("--platform linux-x64", self.flat)
        self.assertIn("--out", self.flat)
        self.assertIn("--version \"$VERSION\"", self.flat)

    def test_pin_comes_from_the_store_manifest(self):
        self.assertIn("scripts/store_pin.py", self.flat)
        self.assertIn('--manifest "$KA_DIR/manifest.json"', self.flat)
        # A pin computed from the pulled file would make the gate's digest
        # check a tautology; keep the store read as the only source. Every
        # local-digest tool is forbidden, not just the one used today.
        for tool in ("sha256sum", "shasum", "hashlib", "openssl dgst",
                     "certutil"):
            self.assertNotIn(tool, self.flat)

    def test_all_three_published_names_are_exported(self):
        for name in ("KYLIN_PUBLISHED_ARTIFACT", "KYLIN_PUBLISHED_SHA256",
                     "KYLIN_PUBLISHED_VERSION"):
            self.assertIn(name, self.flat)
            self.assertIn("%s=" % name, self.flat)
        self.assertIn('>> "$GITHUB_ENV"', self.flat)

    def test_gate_runs_after_the_pull_and_cannot_be_skipped(self):
        pull_at = self.block.index("Pull the published bytes")
        gate_at = self.block.index("Published-bytes E2E gate")
        self.assertLess(pull_at, gate_at)

        gate = _flat(_step(self.block, "Published-bytes E2E gate (scripts/build.py test)"))
        self.assertIn("scripts/build.py test", gate)
        self.assertIn("--platform linux-x64", gate)
        self.assertIn("--e2e-langs cpp", gate)
        self.assertIn("--strict", gate)

        pull = _step(self.block, "Pull the published bytes and pin the store digest")
        self.assertNotIn("continue-on-error", pull)
        self.assertIn("set -euo pipefail", _flat(pull))

    def test_a_pin_pull_disagreement_fails_the_step(self):
        self.assertIn('if [ ! -f "$OUT/$NAME" ]', self.flat)
        self.assertIn("exit 1", self.flat)

    def test_docs_no_longer_claim_the_path_is_unexercised(self):
        readme = _flat(README.read_text(encoding="utf-8"))
        self.assertIn(JOB, readme)
        self.assertIn("kyart pull", readme)
        self.assertNotIn("is not exercised by this workflow", readme)
        self.assertNotIn("exercised by NO stage", _flat(self.text))


if __name__ == "__main__":
    unittest.main()
