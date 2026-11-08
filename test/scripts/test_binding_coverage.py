#!/usr/bin/env python3
"""Regression tests for the binding-coverage gate in `scripts/build.py`.

`check_binding_coverage()` exists to stop a wrapper binding from shipping nothing while
every pipeline stays green, so its own failure modes are the thing worth pinning down.
The two that motivated this file:

1. A binding whose directory holds source but **no** marker file — there is no language
   to key on, so a `LANG_MARKERS`-only scan is blind to it. An Objective-C
   `wrappers/objc/` of `.h`/`.m` files is exactly this case, and if the gate cannot see
   it, the deletion of this repo's objc placeholder would have been unenforced: nothing
   would stop it being re-added as real code and silently never shipping.
2. A language whose marker appears in **two** directories — keying the result by token
   alone collapses the second one behind the first, so a new undelivered binding can hide
   inside an already-recorded language.

Plus the false-positive boundary: the scan must stay shallow, or `test/**/test_runner.csproj`
and `wrappers/dart/android/build.gradle` become obligations the repo does not owe and the
gate gets deleted as noise.

Stdlib only, no toolchain, no network, no build — every case runs on a throwaway fixture
tree under the system temp folder. Run it directly:

    python3 test/scripts/test_binding_coverage.py

It also runs at the end of `scripts/build.py test`, so CI exercises it on every run.
"""

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build.py"


def _load_build_module():
    """Import scripts/build.py as a module (it is a script, not an importable package).

    `sys.dont_write_bytecode` is forced on for the duration: importing it would otherwise
    drop a `scripts/__pycache__/*.pyc` into the repo tree on every CI run, and a runtime
    artifact in the source tree is forbidden (AGENTS.md "Runtime & Temp Files").
    """
    spec = importlib.util.spec_from_file_location("kylinocr_build_script", str(BUILD_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build = _load_build_module()


class BindingCoverageTest(unittest.TestCase):
    """Each test builds a fixture tree and asks the gate about it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-binding-coverage-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    # ── fixture helpers ──────────────────────────────────────────────────────

    def _write(self, relpath, content="# fixture\n"):
        path = self.root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _delivered_wrapper(self, name, marker, content="# fixture\n"):
        return self._write("wrappers/%s/%s" % (name, marker), content)

    def _core(self):
        return self._write("core/local/CMakeLists.txt")

    def _expect_failure(self, root):
        """Run the gate, assert it fails, and return the message it printed.

        `fail()` prints to stderr and calls `sys.exit(1)`, so the actionable text lives
        in the stream, not in the exception — asserting on the message is what pins the
        *fix instruction* down, not just the exit code.

        Backslashes are normalised to `/` so every assertion below is separator-agnostic:
        this suite runs on the Windows agent too, where the gate renders Windows paths
        with `\\` and a POSIX-shaped expectation would fail there and nowhere else.
        """
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit) as ctx:
                build.check_binding_coverage(root)
        self.assertNotEqual(ctx.exception.code, 0)
        return buf.getvalue().replace("\\", "/")

    # ── the happy path ───────────────────────────────────────────────────────

    def test_declared_and_recorded_shape_passes(self):
        """The shape this repo actually has: declared + recorded bindings, no findings."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        self._delivered_wrapper("python", "pyproject.toml")
        self._delivered_wrapper("swift", "Package.swift")
        self._delivered_wrapper("java", "pom.xml")
        detected, markerless = build._detect_bindings(self.root)
        self.assertEqual(sorted(detected), ["cpp", "dart", "java", "python", "swift"])
        self.assertEqual(markerless, [])
        build.check_binding_coverage(self.root)  # must not raise

    # ── failure class 1: a language in neither set ───────────────────────────

    def test_unrecorded_language_fails(self):
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        # `csharp` is the fixture language precisely because it is in LANG_MARKERS but
        # in neither LANGS nor UNDELIVERABLE_LANGS. `go` used to play this role; it is
        # now a declared --lang (Phase 3), so the gate would rightly pass over it.
        self._delivered_wrapper("dotnet", "KylinOcr.csproj")
        message = self._expect_failure(self.root)
        # Assert the rendered sentence, not just the token: a bare assertIn("csharp")
        # would also match the path and would not notice the headline being mangled.
        self.assertIn("csharp detected in this repo", message)
        self.assertIn("UNDELIVERABLE_LANGS", message)
        self.assertIn("dotnet/KylinOcr.csproj", message)

    def test_wildcard_marker_reports_the_matched_file(self):
        """A `*.csproj` marker must be reported as the FILE, not the glob pattern.

        The report is the author's only clue about what to fix, so a path that does not
        exist on disk (`.../wrappers/*.csproj`) makes the message useless.
        """
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        self._write("wrappers/win/test_runner.csproj", "<Project/>\n")
        message = self._expect_failure(self.root)
        self.assertIn("win/test_runner.csproj", message)
        self.assertNotIn("*.csproj", message)

    # ── failure class 2: a binding directory with NO marker at all ───────────

    def test_markerless_binding_directory_fails(self):
        """The ObjC case: real source, no manifest, so no language token exists.

        A `LANG_MARKERS`-only scan cannot see this directory, which is why the gate
        carries the markerless rule. Source nested one or more levels down
        (`include/`, `src/`) must be found too — that is the realistic layout, and a
        depth-1 probe would miss it.
        """
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        self._write("wrappers/objc/include/KylinOcr.h", "// fixture\n")
        self._write("wrappers/objc/src/KylinOcr.m", "// fixture\n")
        detected, markerless = build._detect_bindings(self.root)
        self.assertNotIn("objc", detected, "no marker means no token — that is the point")
        self.assertEqual([p.name for p in markerless], ["objc"])
        message = self._expect_failure(self.root)
        self.assertIn("LANG_MARKERS", message)
        self.assertIn("objc", message)

    def test_stub_directory_is_not_a_binding(self):
        """A docs-only placeholder is not a binding — otherwise the rule cries wolf."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        self._write("wrappers/legacy/README.md", "# gone\n")
        self._write("wrappers/legacy/.gitkeep", "")
        detected, markerless = build._detect_bindings(self.root)
        self.assertEqual(markerless, [])
        build.check_binding_coverage(self.root)  # must not raise

    # ── failure class 3: two directories claiming one recorded language ──────

    def test_second_directory_of_recorded_language_is_not_silent(self):
        """A new `wrappers/<x>/Package.swift` must not hide behind the recorded `swift`."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        self._delivered_wrapper("swift", "Package.swift")
        self._delivered_wrapper("swift-preview", "Package.swift")
        detected, markerless = build._detect_bindings(self.root)
        self.assertEqual(len(detected["swift"]), 2,
                         "both directories must be recorded, not collapsed into one")
        self.assertEqual(markerless, [])
        # Reported, but NOT a failure: the red line is a binding that ships nothing.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.check_binding_coverage(self.root)
        self.assertIn("2 directories present a 'swift' binding", out.getvalue())

    def test_stale_undeliverable_entry_warns_without_failing(self):
        """A record whose language is gone is bookkeeping, not a missing deliverable."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.check_binding_coverage(self.root)  # must not raise
        self.assertIn("no binding was detected", out.getvalue())

    def test_language_in_both_sets_is_reported(self):
        """A declared language that also carries a source-only record is contradictory.

        The gate passes (the language IS accounted for), but the stale record makes the
        summary claim it is source-only, so it has to be surfaced.
        """
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        original = build.UNDELIVERABLE_LANGS
        build.UNDELIVERABLE_LANGS = dict(original, dart="stale record")
        self.addCleanup(setattr, build, "UNDELIVERABLE_LANGS", original)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.check_binding_coverage(self.root)  # must not raise
        self.assertIn("BOTH LANGS and UNDELIVERABLE_LANGS", out.getvalue())

    # ── failure class 4: a directory sharing another language's manifest ─────

    def test_shared_manifest_directory_reports_its_own_language(self):
        """`wrappers/js-lite` is an npm package too; it must not be credited to `node`.

        `package.json` maps to the declared `node` language, so a marker-only scan
        would report the WASM binding under `node` — where its (currently absent)
        deliverable status is never recorded, and an undelivered binding looks
        delivered. BINDING_DIR_LANGS pins the directory to its own token instead.
        """
        self._core()
        self._delivered_wrapper("node", "package.json")
        self._delivered_wrapper("js-lite", "package.json")
        detected, markerless = build._detect_bindings(self.root)
        self.assertEqual(sorted(detected), ["cpp", "js-lite", "node"])
        self.assertEqual(len(detected["node"]), 1, "node must keep exactly its own directory")
        self.assertEqual(markerless, [])
        build.check_binding_coverage(self.root)  # js-lite is recorded, so this must not raise

    def test_pinned_directory_without_its_marker_is_still_markerless(self):
        """The pin resolves a TOKEN; it does not excuse a missing manifest."""
        self._core()
        self._delivered_wrapper("node", "package.json")
        self._write("wrappers/js-lite/index.js", "module.exports = {};\n")
        detected, markerless = build._detect_bindings(self.root)
        self.assertNotIn("js-lite", detected)
        self.assertEqual([p.name for p in markerless], ["js-lite"])

    # ── the false-positive boundary (why the scan stays shallow) ─────────────

    def test_nested_projects_are_not_bindings(self):
        """Depth-2 markers are platform/test projects, never bindings of their own."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        # All three of these really exist in this repo and must stay out of scope.
        self._write("test/core/runners/windows/test_runner.csproj", "<Project/>\n")
        self._write("wrappers/dart/android/build.gradle", "plugins {}\n")
        self._write("core/native/ohos/src/main/cpp/CMakeLists.txt")
        detected, markerless = build._detect_bindings(self.root)
        self.assertNotIn("csharp", detected)
        self.assertNotIn("java", detected)
        self.assertEqual(sorted(detected), ["cpp", "dart"])
        self.assertEqual(markerless, [])

    def test_core_children_are_modules_not_bindings(self):
        """`core/` holds modules of ONE binding, so the markerless rule must skip them."""
        self._core()
        self._write("core/cloud/kylin_cloud.h", "// fixture\n")
        self._write("core/native/kylin_native.cpp", "// fixture\n")
        self._delivered_wrapper("dart", "pubspec.yaml")
        detected, markerless = build._detect_bindings(self.root)
        self.assertEqual(sorted(detected), ["cpp", "dart"])
        self.assertEqual(markerless, [], "a core module without a marker is not a binding")


if __name__ == "__main__":
    unittest.main(verbosity=2)
