#!/usr/bin/env python3
"""Guards the Dart wrapper's thin surface (TODO-013, extended by TODO-019).

The wrapper is FFI glue: type conversion, handle lifecycle and error mapping,
plus the descriptor-only native model plugin registry selected at build time.
This test fails closed when business logic creeps back in, because a single
convenient `OcrEngine`/provider in one language wrapper is exactly how the
bindings drifted apart in the first place.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DART = REPO_ROOT / "wrappers" / "dart"
LIB = DART / "lib"

ALLOWED_LIB_FILES = {
    "kylin_ocr.dart",
    "src/ffi/kylin_ocr_bindings.dart",
    # TODO-020: thin FFI over the core cloud ABI; no vendor logic in Dart.
    "src/ffi/kylin_cloud_bindings.dart",
    # TODO-021: thin FFI over the core generic facade; no OCR logic in Dart.
    "src/facade.dart",
    # Descriptor-only plugin registry (TODO-019): no inference, no I/O.
    "src/model_profile.dart",
    # TODO-029: pure string paths for bundled tiny assets; no I/O or inference.
    "src/mobile_model_assets.dart",
    "src/model_profiles/v4_baseline.dart",
    "src/model_profiles/v6_desktop.dart",
    "src/model_profiles/example_plugin.dart",
}

# A thin binding may depend on `ffi` (struct/path helpers) and `path`; anything
# else in a wrapper is a business-logic smell (network, imaging, hashing).
ALLOWED_DART_DEPS = {"flutter", "ffi", "path", "flutter_test"}


def _declared_dependencies(pubspec):
    deps, section = set(), None
    for raw in pubspec.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith(" "):
            section = line[:-1] if line.endswith(":") else None
            continue
        if section in ("dependencies", "dev_dependencies") \
                and line.startswith("  ") and not line.startswith("    ") \
                and ":" in line:
            deps.add(line.strip().split(":", 1)[0])
    return deps


class DartThinSurfaceTest(unittest.TestCase):
    def test_the_package_only_ships_the_ffi_glue(self):
        present = {path.relative_to(LIB).as_posix()
                   for path in LIB.rglob("*.dart")}
        self.assertEqual(present, ALLOWED_LIB_FILES,
                         "the Dart package gained business logic: %s"
                         % sorted(present - ALLOWED_LIB_FILES))

    def test_the_entrypoint_re_exports_only_the_bindings(self):
        exports = [line.strip() for line in
                   (LIB / "kylin_ocr.dart").read_text(encoding="utf-8").splitlines()
                   if line.strip().startswith("export ")]
        self.assertEqual(exports, [
            "export 'src/ffi/kylin_ocr_bindings.dart';",
            "export 'src/ffi/kylin_cloud_bindings.dart';",
            "export 'src/facade.dart';",
            "export 'src/model_profile.dart';",
            "export 'src/mobile_model_assets.dart';",
            "export 'src/model_profiles/example_plugin.dart';",
            "export 'src/model_profiles/v4_baseline.dart';",
            "export 'src/model_profiles/v6_desktop.dart';",
        ])

    def test_the_package_declares_no_plugin_assets_or_heavy_deps(self):
        pubspec = (DART / "pubspec.yaml").read_text(encoding="utf-8")
        keys = {line.split(":", 1)[0] for line in pubspec.splitlines()
                if line and not line.startswith((" ", "#")) and ":" in line}
        for forbidden in ("plugin", "assets"):
            # Top-level keys only: no plugin or asset section. (`flutter:` may
            # still appear as an INDENTED dependency entry.)
            self.assertNotIn(forbidden, keys,
                             "`%s:` must not be declared: the wrapper is FFI glue"
                             % forbidden)
        for forbidden in ("http:", "image:", "crypto:"):
            self.assertNotIn("\n  " + forbidden, pubspec,
                             "`%s` must not be a dependency: the wrapper owns no "
                             "I/O or business logic" % forbidden)
        self.assertEqual(_declared_dependencies(pubspec), ALLOWED_DART_DEPS,
                         "unexpected Dart dependency — wrappers own no I/O or "
                         "business logic")

    def test_no_provider_or_engine_surface_survives_in_dart(self):
        banned = ("MethodChannel", "OcrEngine", "OcrConfig", "OcrProvider")
        for path in LIB.rglob("*.dart"):
            source = path.read_text(encoding="utf-8")
            for token in banned:
                self.assertNotIn(token, source,
                                 "%s mentions `%s` — that belongs to the app or core"
                                 % (path.relative_to(REPO_ROOT), token))

    def test_model_profile_files_are_descriptors_not_an_engine(self):
        for relative in sorted(ALLOWED_LIB_FILES - {
                "kylin_ocr.dart", "src/ffi/kylin_ocr_bindings.dart",
                "src/ffi/kylin_cloud_bindings.dart", "src/facade.dart"}):
            source = (LIB / relative).read_text(encoding="utf-8")
            for token in ("dart:ffi", "DynamicLibrary", "dart:io", "recognize(",
                          "package:http"):
                self.assertNotIn(
                    token, source,
                    "%s contains engine/I/O code `%s`; the registry only "
                    "resolves descriptors" % (relative, token))

    def test_a_missing_core_is_a_hard_error_not_a_pure_dart_path(self):
        source = (LIB / "src" / "ffi" / "kylin_ocr_bindings.dart").read_text(
            encoding="utf-8")
        self.assertIn("DynamicLibrary.open", source)
        # No silent fallback: the required modules load eagerly in the constructor.
        self.assertNotIn("catch (_)", source)
        self.assertNotIn("enableFallback", source)

    def test_the_removed_facade_left_no_references(self):
        roots = [REPO_ROOT / "README.md", REPO_ROOT / "AGENTS.md",
                 REPO_ROOT / "wrappers", REPO_ROOT / "examples",
                 REPO_ROOT / "samples", REPO_ROOT / "scripts",
                 REPO_ROOT / "test", REPO_ROOT / ".github", REPO_ROOT / ".woodpecker"]
        hits = []
        for root in roots:
            paths = root.rglob("*") if root.is_dir() else [root]
            for path in paths:
                if not path.is_file() or path == Path(__file__):
                    continue
                # A changelog must be able to name the artefact it retired;
                # everywhere else the name means a reference to a deleted demo.
                if path == DART / "CHANGELOG.md":
                    continue
                if path.suffix not in {".md", ".dart", ".yaml", ".yml", ".py", ".json"}:
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                if "dart_with_wrapper" in text:
                    hits.append(str(path.relative_to(REPO_ROOT)))
        self.assertEqual(hits, [], "stale references to the removed facade demo")


if __name__ == "__main__":
    unittest.main()
