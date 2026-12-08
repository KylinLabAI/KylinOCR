"""TODO-014 — release-tag / CI-cadence contract.

Pins the four cadence stages of `sdk-e2e-sample-app-matrix.md` §8.3 over the
actual workflow files, so a later edit cannot silently drop a stage:

  1. pull request — offline build + quality gate, no store, no publish;
  2. `-rcN` pre-release — full native matrix + E2E, then publish;
  3. nightly — the same native E2E matrix on a schedule, strict;
  4. official `v*` — smoke against the bytes of the release just cut.

Also pins the TWO tag sets (Unified Build & Publish Engine §12–§14): the source
tag is the bare version, while the KylinArtifacts release tag is
`<product>-v<version>` and is created centrally — so no statement may claim one
shape for both. Also covers the failure-artifact contract and the rule that the
write token is scoped to the publish job instead of the workflow.

    python3 test/scripts/test_ci_cadence.py
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = SDK_ROOT / ".github" / "workflows"
BUILD_SCRIPT = SDK_ROOT / "scripts" / "build.py"

CI = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
RELEASE = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
NIGHTLY = (WORKFLOWS / "nightly.yml").read_text(encoding="utf-8")

DESKTOP_ROWS = ("darwin-arm64", "darwin-x64", "linux-x64", "windows-x64")

# The stage-1 and stage-3 jobs never need the store; stage-2/4 do.
PUBLISH = re.compile(r"build\.py\s+publish")
# `--e2e-langs` IS the E2E switch; a bare `--e2e` does not exist in the CLI.
E2E_LANGS = re.compile(r"--e2e-langs\b")
BARE_E2E = re.compile(r"--e2e(?!-langs)")


def _job_block(text, name):
    """Return the YAML chunk of job `name` (from its key to the next 2-space key)."""
    start = text.find(f"\n  {name}:\n")
    if start < 0:
        raise AssertionError(f"job {name!r} not found")
    rest = text[start + 1:]
    nxt = re.search(r"\n  [a-z][a-z0-9-]*:\n", rest)
    return rest[: nxt.start()] if nxt else rest


def _commands(block):
    """The job's command text: `run:` bodies without step names or comments.

    Step NAMES like `Build the cpp sample (scripts/build.py build)` contain the
    very token a command assertion looks for, so keeping them would let the order
    assertions pass without a real command.
    """
    return "\n".join(
        ln for ln in block.splitlines()
        if not ln.lstrip().startswith(("- name:", "#")))


def _matrix_rows(block):
    """Map `<platform>` -> the text of its `include:` matrix entry."""
    rows = {}
    for chunk in re.split(r"\n\s+- platform:\s*", block)[1:]:
        rows[chunk.splitlines()[0].strip()] = chunk
    return rows


class CadenceStages(unittest.TestCase):
    def test_stage1_pull_request_gate_is_offline(self):
        self.assertIn("\n  pull_request:\n", CI)
        job = _job_block(CI, "pr-offline")
        self.assertIn("build.py build", job)
        self.assertIn("build.py test", job)
        # Offline by contract: no `publish` subcommand and no store checkout.
        self.assertNotRegex(job, PUBLISH)
        self.assertNotIn("KYLINARTIFACTS", job)

    def test_stage2_rc_jobs_are_dispatch_only(self):
        for job in ("build-test-package", "build-any-apple", "build-native",
                    "test", "publish-test-package"):
            block = _job_block(CI, job)
            self.assertIn("github.event_name == 'workflow_dispatch'", block,
                          f"{job} must not run on a pull-request event")
            self.assertIn("'-rc'", block)

    def test_stage2_rc_runs_the_full_native_e2e_matrix(self):
        block = _job_block(CI, "build-native")
        rows = _matrix_rows(block)
        for row in DESKTOP_ROWS:
            self.assertIn(row, rows)
            # Bound to the ROW: moving `e2e: true` onto a mobile row must fail.
            self.assertRegex(rows[row], r"(?m)^\s+e2e:\s*true\s*$", row)
        for row in ("android-arm64", "ios-arm64", "ohos-arm64"):
            self.assertIn(row, rows)
            self.assertNotRegex(rows[row], r"(?m)^\s+e2e:\s*true\s*$", row)
        # The switch and the strict flag must be on the COMMAND, not in a comment.
        commands = _commands(block)
        self.assertRegex(commands, E2E_LANGS)
        self.assertIn("--strict", commands)

    def test_stage3_nightly_is_scheduled_and_strict(self):
        self.assertIn("schedule:", NIGHTLY)
        self.assertIn("cron:", NIGHTLY)
        # Bound to the matrix rows, not a whole-file `platform:` search.
        rows = _matrix_rows(_job_block(NIGHTLY, "e2e"))
        for row in DESKTOP_ROWS:
            self.assertIn(row, rows)
        # `--e2e-langs` is the actual switch; a bare `--e2e` is not a CLI option.
        commands = _commands(_job_block(NIGHTLY, "e2e"))
        self.assertRegex(commands, E2E_LANGS)
        self.assertNotRegex(NIGHTLY, BARE_E2E)
        self.assertIn("--strict", commands)
        self.assertNotRegex(NIGHTLY, PUBLISH)
        # `--strict` needs the sample runner, and only `build` produces one.
        build = commands.find("build.py build")
        test = commands.find("build.py test")
        self.assertGreaterEqual(build, 0, "nightly must build the sample")
        self.assertGreaterEqual(test, 0, "nightly must run the E2E gate")
        self.assertLess(build, test)

    def test_stage4_official_smoke_consumes_the_released_bytes(self):
        job = _job_block(RELEASE, "official-smoke")
        # A separate job that waits for the cut — not a step inside it.
        self.assertIn("needs: [publish-release]", job)
        self.assertIn("gh release download", job)
        self.assertIn("KYLIN_PUBLISHED_ARTIFACT", job)
        self.assertIn("KYLIN_PUBLISHED_SHA256", job)
        self.assertIn("KYLIN_PUBLISHED_VERSION", job)
        # The download names the archive and its sidecar, nothing broader.
        self.assertIn("kylinocr-${VERSION}-linux-x64.tar.gz.sha256", job)
        # Build before test: `--strict` requires the sample runner.
        commands = _commands(job)
        build = commands.find("build.py build")
        test = commands.find("build.py test")
        self.assertGreaterEqual(build, 0, "official smoke must build the sample")
        self.assertGreaterEqual(test, 0, "official smoke must run the gate")
        self.assertLess(build, test)
        # `--e2e-langs` is the switch; `--e2e` does not exist (argparse exit=2).
        self.assertRegex(commands, E2E_LANGS)
        self.assertNotRegex(job, BARE_E2E)
        # Stage 4 gates the downstream steps: neither mirroring nor the "Released"
        # notice may run before the official bytes proved themselves.
        for downstream in ("mirror-gitee", "notify"):
            header = _job_block(RELEASE, downstream).split("runs-on:")[0]
            self.assertIn("official-smoke", header, downstream)
        # The cut must precede the smoke in the file (the release owns the bytes).
        self.assertLess(RELEASE.find("gh release create"),
                        RELEASE.find("gh release download"))


class TagShape(unittest.TestCase):
    def test_source_tag_is_bare_and_store_tag_is_product_prefixed(self):
        """Engine §12–§14: source tag `v<version>[-rcN]`; central tag `<product>-v<version>`."""
        for name, text in (("ci.yml", CI), ("release.yml", RELEASE),
                           ("nightly.yml", NIGHTLY)):
            # Tag auto-trigger stays disabled (app-ci-workflow-creator), so no
            # workflow can encode a tag shape in a `tags:` filter at all.
            self.assertNotRegex(text, r"(?m)^\s+tags:\s*$", name)
            self.assertNotIn("refs/tags/kylinocr", text, name)
            # A bare-only claim without naming its tag set is what made the two
            # contracts look contradictory; it must not come back.
            self.assertNotIn("never a product-prefixed name", text, name)
            self.assertNotIn("never product-prefixed", text, name)
        # The dispatch input takes a BARE version...
        self.assertIn("e.g. v1.2.0", RELEASE)
        # ...while the product prefix belongs to the ASSET name derived from it.
        self.assertIn("kylinocr-${VERSION}-linux-x64.tar.gz", RELEASE)
        # The workflow header must name BOTH tag sets, so a reader is never left
        # with half of the rule (SDK architecture §7.1 "Tag Naming").
        for text, name in ((CI, "ci.yml"), (RELEASE, "release.yml")):
            # YAML comments wrap and keep a leading `#`, so compare on a
            # comment-stripped, whitespace-normalized copy.
            flat = re.sub(r"\s+", " ", re.sub(r"(?m)^\s*#\s?", "", text))
            self.assertIn("SOURCE tag", flat, name)
            self.assertIn("KylinArtifacts RELEASE tag", flat, name)
            self.assertIn("kylinocr-v0.1.0" if name == "ci.yml" else "kylinocr-vX.Y.Z",
                          flat, name)
        # The script README carries the same rule; it used to state only the bare
        # half, which is how the two contracts came to look contradictory.
        readme = " ".join((SDK_ROOT / "scripts" / "README.md")
                          .read_text(encoding="utf-8").split())
        self.assertIn("source tag", readme)
        self.assertIn("KylinArtifacts release tag", readme)
        self.assertNotIn("never product-prefixed", readme)

    def test_rc_and_official_versions_stay_apart(self):
        self.assertIn("'-rc'", CI)
        self.assertIn("-rc[0-9]", RELEASE)


class VersionGateTagSets(unittest.TestCase):
    """scripts/build.py validates the SOURCE tag; the store tag is rejected by name."""

    @staticmethod
    def _build():
        spec = importlib.util.spec_from_file_location("kylinocr_build_tagshape", BUILD_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = previous
        return module

    def test_bare_source_tags_are_accepted(self):
        build = self._build()
        for value in ("v0.1.0", "v1.2.3", "v1.2.3-rc1", "v2-rc4"):
            self.assertTrue(build.VERSION_RE.match(value), value)

    def test_product_prefixed_value_is_rejected_with_the_store_tag_reason(self):
        build = self._build()
        for value, version in (("kylinocr-v1.2.3", "v1.2.3"),
                               ("KylinOCR-v1.2.3", "v1.2.3"),
                               ("legacy-asr-v2-rc1", "v2-rc1")):
            reason = build._invalid_version_reason(value)
            self.assertIn("KylinArtifacts RELEASE tag", reason, value)
            self.assertIn("'%s'" % version, reason, value)
        # A malformed value keeps the grammar error instead of the tag-set hint.
        self.assertIn("must be v", build._invalid_version_reason("1.2.3"))
        self.assertNotIn("KylinArtifacts", build._invalid_version_reason("1.2.3"))


class FailureArtifacts(unittest.TestCase):
    def test_every_executing_workflow_uploads_on_failure(self):
        for name, text in (("ci.yml", CI), ("release.yml", RELEASE),
                           ("nightly.yml", NIGHTLY)):
            self.assertIn("if: failure()", text, name)
            self.assertRegex(text, r"name: [a-z0-9-]*failure[a-z0-9-]*")

    def test_failure_upload_carries_results_and_logs(self):
        for text in (CI, RELEASE, NIGHTLY):
            self.assertIn("build/**/test/**", text)
            self.assertIn("build/**/*.log", text)


class WorkflowHygiene(unittest.TestCase):
    def test_no_cross_workflow_chaining(self):
        for text in (CI, RELEASE, NIGHTLY):
            self.assertNotIn("workflow_run", text)

    def test_write_token_is_scoped_to_the_publish_job(self):
        block = CI[CI.find("\npermissions:\n"): CI.find("\njobs:\n")]
        self.assertNotIn("actions: write", block)
        self.assertIn("actions: write", _job_block(CI, "publish-test-package"))
        # The official-bytes smoke only reads bytes: it must not inherit the
        # workflow-level write token.
        smoke = _job_block(RELEASE, "official-smoke").split("steps:")[0]
        self.assertIn("permissions:", smoke)
        self.assertNotIn("actions: write", smoke)
        self.assertNotIn("contents: write", smoke)


if __name__ == "__main__":
    unittest.main(verbosity=2)
