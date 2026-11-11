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
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_second_directory_of_declared_language_is_not_silent(self):
        """A new `wrappers/<x>/Package.swift` must not hide behind the declared `swift`."""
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
        """A record whose language is gone is bookkeeping, not a missing deliverable.

        P5-D emptied the real map, so the stale case is injected here rather than
        depending on a live entry: the gate's contract is what is pinned, not the
        present emptiness of `UNDELIVERABLE_LANGS`.
        """
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        stale = dict(build.UNDELIVERABLE_LANGS, ghost="source-only fixture wrapper")
        out = io.StringIO()
        with mock.patch.object(build, "UNDELIVERABLE_LANGS", stale):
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
        # `js-lite` is DECLARED since P4.2b (it owns the `wasm-any` slot), so the
        # gate must accept it — the pin is what keeps it from being credited to node.
        build.check_binding_coverage(self.root)  # must not raise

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
        """Nested project markers are platform/test projects, never bindings of their own."""
        self._core()
        self._delivered_wrapper("dart", "pubspec.yaml")
        # These are the nested-project shapes a depth-1 scan must ignore: a test
        # runner, a wrapper-internal Gradle app, and a per-platform core project.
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


class ReleaseSlotContractTest(unittest.TestCase):
    """Plan §7 P4.2b: `js-lite` is a DECLARED deliverable whose slot is BLOCKED.

    Declaring the language without the slot would ship it nowhere; declaring the slot
    and requiring it would make every honest release unpublishable; making the blocker
    silent would let the slot be "satisfied" with a placeholder. All three are pinned
    here, because the difference between "blocked" and "simulated" is one commit away.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-release-slot-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_js_lite_declared_with_a_wasm_token(self):
        """`js-lite` delivers; its slot token is `wasm`, and that token IS nameable."""
        self.assertIn("js-lite", build.LANGS)
        self.assertNotIn("js-lite", build.UNDELIVERABLE_LANGS,
                         "a declared language must not keep its source-only record")
        self.assertEqual(build.JS_LITE_STORE_TOKEN, "wasm")
        slot = build.JS_LITE_STORE_TOKEN + "-any"
        self.assertIn(slot, build.EXPECTED_RELEASE_SLOTS)
        self.assertIn(slot, build.BLOCKED_RELEASE_SLOTS)
        # The hyphenated `js-lite` cannot be a `<language>` segment, which is exactly
        # why the store token is a separate, registered value.
        self.assertIsNotNone(build.ASSET_NAME_RE.match(
            build.asset_name("v1.2.3", "any", ".tar.gz", language=build.JS_LITE_STORE_TOKEN)))

    def test_blocked_slot_is_not_required_but_never_staged(self):
        self._use_slots(("dart-any", "wasm-any"), {"wasm-any": "fixture: no producer"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build._assert_release_completeness(["dart-any"], strict=True)  # must not raise
        self.assertIn("blocked slot wasm-any", out.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit) as ctx:
                build._assert_release_completeness(["dart-any", "wasm-any"], strict=False)
        self.assertNotEqual(ctx.exception.code, 0)
        self.assertIn("can only be a simulation", buf.getvalue())

    def test_blocked_slot_must_first_be_a_required_slot(self):
        self._use_slots(("dart-any",), {"wasm-any": "fixture: orphan"})
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit):
                build._assert_release_completeness(["dart-any"], strict=False)
        self.assertIn("must first be a required one", buf.getvalue())

    def test_blocked_package_stages_nothing(self):
        """No core => no `-any` asset, and the reason names the blocker. Never a stub."""
        self._set_core_env(None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.assemble_js_lite_package(self.root, "v1.2.3", strict=False)
        message = out.getvalue()
        self.assertIn("BLOCKED, not simulated", message)
        self.assertIn(build.WASM_CORE_ENV, message)
        self.assertFalse((self.root / "pkg").exists(),
                         "a blocked package must not stage a placeholder archive")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                build.assemble_js_lite_package(self.root, "v1.2.3", strict=True)

    def test_wasm_core_problem_distinguishes_absent_incomplete_and_placeholder(self):
        self._set_core_env(None)
        self.assertIn("R-10", build.wasm_core_problem())
        (self.root / "core-file").write_text("", encoding="utf-8")
        self._set_core_env(str(self.root / "core-file"))
        self.assertIn("is not a directory", build.wasm_core_problem())
        self._set_core_env(str(self.root))
        self.assertIn("kylin_ocr.wasm", build.wasm_core_problem())  # both assets missing
        (self.root / "kylin_ocr.js").write_text("// fixture glue\n", encoding="utf-8")
        self.assertIn("kylin_ocr.wasm", build.wasm_core_problem())
        # An empty file has the right NAME but is a placeholder - it must not package.
        (self.root / "kylin_ocr.wasm").write_text("", encoding="utf-8")
        self.assertIn("wasm magic", build.wasm_core_problem())
        # A header-only stub is structurally a module but carries no section data.
        (self.root / "kylin_ocr.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")
        self.assertIn("8-byte header", build.wasm_core_problem())
        # Magic + version 1 + one (empty) custom section is the smallest plausible module.
        (self.root / "kylin_ocr.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00" + b"\x00\x01\x00")
        self.assertEqual(build.wasm_core_problem(), "")
        (self.root / "kylin_ocr.js").write_text("", encoding="utf-8")
        self.assertIn("is empty", build.wasm_core_problem())

    # ── helpers ──────────────────────────────────────────────────────────────

    def _use_slots(self, expected, blocked):
        originals = (build.EXPECTED_RELEASE_SLOTS, build.BLOCKED_RELEASE_SLOTS)
        build.EXPECTED_RELEASE_SLOTS, build.BLOCKED_RELEASE_SLOTS = expected, blocked
        self.addCleanup(setattr, build, "EXPECTED_RELEASE_SLOTS", originals[0])
        self.addCleanup(setattr, build, "BLOCKED_RELEASE_SLOTS", originals[1])

    def _set_core_env(self, value):
        original = os.environ.get(build.WASM_CORE_ENV)

        def restore():
            if original is None:
                os.environ.pop(build.WASM_CORE_ENV, None)
            else:
                os.environ[build.WASM_CORE_ENV] = original

        self.addCleanup(restore)
        if value is None:
            os.environ.pop(build.WASM_CORE_ENV, None)
        else:
            os.environ[build.WASM_CORE_ENV] = value


class Arm64DesktopSlotTest(unittest.TestCase):
    """Plan §7 P5-B: `windows-arm64` / `linux-arm64` are REGISTERED and BLOCKED.

    The dishonest alternatives are pinned here: declaring the slots without blocking
    them makes every honest release unpublishable; putting the slugs in
    `PRODUCIBLE_MATRIX` without an aarch64 producer makes an x64 core ship under an
    arm64 name; leaving them out of `EXPECTED_RELEASE_SLOTS` keeps the gap invisible.
    """

    SLUGS = ("windows-arm64", "linux-arm64")

    def test_slugs_are_registered_capabilities(self):
        for slug in self.SLUGS:
            self.assertIn(slug, build.PLATFORM_SLUGS, slug)
            # Nameable as a publish asset (a cpp core carries no language segment).
            self.assertIsNotNone(build.ASSET_NAME_RE.match(
                build.asset_name("v1.2.3", slug, ".tar.gz")), slug)
            # At least one host's capability envelope admits it; a slug no host may
            # ever be asked to cross-build would be a dead registration.
            self.assertTrue(any(slug in row for row in build.HOST_MATRIX.values()), slug)

    def test_slots_are_declared_and_blocked(self):
        for slug in self.SLUGS:
            self.assertIn(slug, build.EXPECTED_RELEASE_SLOTS, slug)
            self.assertIn(slug, build.BLOCKED_RELEASE_SLOTS, slug)
            reason = build.BLOCKED_RELEASE_SLOTS[slug]
            self.assertIn("ONNX Runtime", reason)
            self.assertIn("KylinMask", reason)
            self.assertIn("PRODUCIBLE_MATRIX", reason)
            self.assertIn("never simulated", reason)

    def test_no_host_can_produce_them(self):
        """The blocked record must agree with the producible set — no false capability."""
        for host, row in build.PRODUCIBLE_MATRIX.items():
            for slug in self.SLUGS:
                self.assertNotIn(slug, row, "%s must not claim %s" % (host, slug))

    def test_forced_build_is_rejected_with_the_arm64_reason(self):
        host = build.host_key()
        checked = 0
        for slug in self.SLUGS:
            if slug not in build.HOST_MATRIX[host]:
                continue  # outside the capability envelope: rejected earlier, by design
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                with self.assertRaises(SystemExit):
                    build.resolve_platform(slug, allow_cross=True)
            message = buf.getvalue()
            # Per-slug, not on the accumulated buffer: one slug carrying the hint must
            # not mask the other silently losing it.
            self.assertIn("aarch64", message, slug)
            self.assertIn("BLOCKED_RELEASE_SLOTS", message, slug)
            self.assertIn("never simulated", message, slug)
            checked += 1
        self.assertGreater(checked, 0,
                           "no registered arm64 slug is inside host %s's envelope" % host)

    def test_honest_release_stays_publishable_and_a_staged_arm64_slot_is_fatal(self):
        """Real constants: subtract the blocked slots -> publishable; stage one -> fatal."""
        required = [s for s in build.EXPECTED_RELEASE_SLOTS
                    if s not in build.BLOCKED_RELEASE_SLOTS]
        with contextlib.redirect_stdout(io.StringIO()):
            build._assert_release_completeness(required, strict=True)  # must not raise
        # Fatal in EVERY mode, not just --strict: a staged blocked slot is a fabrication.
        for strict in (False, True):
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                with self.assertRaises(SystemExit):
                    build._assert_release_completeness(
                        required + ["linux-arm64"], strict=strict)
            self.assertIn("can only be a simulation", buf.getvalue(), "strict=%s" % strict)


class SourceBindingAssetTest(unittest.TestCase):
    """Plan §7 P5-D: `swift` / `java` retire the source-only exception.

    The slice is worth pinning because the failure mode it closes is silent: a wrapper
    that exists, compiles nowhere in CI, and ships nothing looks identical to a healthy
    one unless the DECLARATION and the SLOT are asserted. These cases check the record
    (`LANGS`, `UNDELIVERABLE_LANGS`), the deliverable (`swift-any` / `java-any` as
    required slots), the packaging shape (SwiftPM tarball vs compiled jar), and the
    toolchain tier — java must never be exempt from the build preflight, because its
    asset is compiled.
    """

    def test_swift_and_java_are_declared_and_no_longer_recorded(self):
        for lang in ("swift", "java"):
            self.assertIn(lang, build.LANGS, lang)
            self.assertNotIn(lang, build.UNDELIVERABLE_LANGS, lang)
        # The record itself must stay in place: a future source-only wrapper goes here
        # instead of silently vanishing from the gates. P5-D's contract is that it is
        # EMPTY, which `NotIn` above cannot pin (another entry could coexist silently).
        self.assertEqual({}, build.UNDELIVERABLE_LANGS,
                         "P5-D retires the last source-only entries")

    def test_any_slots_are_required_not_blocked(self):
        required = [s for s in build.EXPECTED_RELEASE_SLOTS
                    if s not in build.BLOCKED_RELEASE_SLOTS]
        for slot in ("swift-any", "java-any"):
            self.assertIn(slot, required, slot)
            self.assertNotIn(slot, build.BLOCKED_RELEASE_SLOTS, slot)
            # Not merely present in the constant: a release that OMITS the slot must
            # fail, which is what makes each one a required deliverable rather than
            # a name the build happens to mention.
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                with self.assertRaises(SystemExit):
                    build._assert_release_completeness(
                        [s for s in required if s != slot], strict=True)
            self.assertIn(slot, buf.getvalue(), slot)

    def test_assets_match_the_store_name_contract(self):
        swift = build.asset_name("v1.2.3", "any", ".tar.gz", language="swift")
        java = build.asset_name("v1.2.3", "any", ".jar", language="java")
        self.assertEqual("kylinocr-v1.2.3-swift-any.tar.gz", swift)
        self.assertEqual("kylinocr-v1.2.3-java-any.jar", java)
        for name in (swift, java):
            self.assertIsNotNone(build.ASSET_NAME_RE.match(name), name)
        # The BUILD BRANCH must actually ask for those extensions: java ships a compiled
        # jar and swift a source tarball, so the reverse wiring has to be impossible.
        source = (Path(__file__).resolve().parents[2] / "scripts" / "build.py").read_text(
            encoding="utf-8")
        self.assertIn('".jar", language="java"', source)
        self.assertNotIn('".tar.gz", language="java"', source)
        # swift goes through the generic source-package assembler, which derives the
        # `swift-any.tar.gz` name from the language token passed at the call site.
        self.assertIn('version, "swift", REPO_ROOT / "wrappers" / "swift"', source)

    def test_swift_is_source_only_but_java_requires_a_compiler(self):
        self.assertIn("swift", build.SOURCE_ONLY_BUILD_LANGS)
        self.assertNotIn("java", build.SOURCE_ONLY_BUILD_LANGS)
        # A JRE-only host must not look ready to stage a compiled jar.
        self.assertEqual(("javac", "jar"), build.LANG_TOOL_PROBES["java"])

    def test_javac_major_parser(self):
        self.assertEqual(22, build.parse_javac_major("javac 22.0.2"))
        self.assertEqual(21, build.parse_javac_major("javac 21.0.5"))
        self.assertEqual(8, build.parse_javac_major("javac 1.8.0_202"))
        self.assertIsNone(build.parse_javac_major(""))
        self.assertIsNone(build.parse_javac_major("openjdk version \"22\""))

    def test_java_blocker_is_actionable_and_names_jdk_22(self):
        with mock.patch.object(build.shutil, "which", return_value=None):
            problem = build.java_release_problem()
        self.assertIn("javac is not on PATH", problem)
        self.assertIn("JDK 22", problem)
        self.assertIn("COMPILED", problem)

    def test_java_build_without_a_jdk_is_fatal_under_strict_and_skipped_otherwise(self):
        """No source tarball may stand in for the jar (that is the retired behaviour)."""
        with mock.patch.object(build, "java_release_problem",
                               return_value="javac is Java 21 — too old"):
            root = Path(tempfile.mkdtemp())
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                build.assemble_java_package(root, "v1.2.3", strict=False)
            self.assertIn("skip [java]", buf.getvalue())
            self.assertFalse((root / "pkg").exists(),
                             "a skipped java build must stage NOTHING (no source stand-in)")
            with self.assertRaises(SystemExit):
                build.assemble_java_package(Path(tempfile.mkdtemp()), "v1.2.3",
                                            strict=True)

    def test_structural_compile_never_goes_green_by_skipping_under_strict(self):
        """A present-but-JDK-21 `javac` passes the probe yet cannot compile the wrapper.

        `select_langs` only answers "is some javac on PATH", so without this the strict
        `test` tier would exit 0 having compiled nothing.
        """
        src = Path(tempfile.mkdtemp())
        with mock.patch.object(build, "java_release_problem",
                               return_value="javac is Java 21 — too old"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                build._javac_check(src, strict=False)
            self.assertIn("skipping the structural compile", buf.getvalue())
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    build._javac_check(src, strict=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
