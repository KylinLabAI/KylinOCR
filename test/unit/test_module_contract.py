"""Unit tests for TODO-038's single consumer-side module contract."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import module_contract as mc  # noqa: E402

FORBIDDEN_DIRS = ("/usr/lib", "/usr/local/lib", "System32",
                  "/System/Library/Frameworks")


def source_files():
    for base in (ROOT / "scripts", ROOT / "wrappers", ROOT / "samples",
                 ROOT / "test" / "e2e", ROOT / "test" / "runners",
                 ROOT / "test" / "scripts"):
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in {
                    ".py", ".js", ".mjs", ".dart", ".java", ".kt", ".swift",
                    ".go", ".rs", ".sh", ".cmd", ".yml", ".yaml"}:
                continue
            if path.name == "module_contract.py":
                continue
            if any(part in {"node_modules", "build", ".dart_tool"}
                   for part in path.parts):
                continue
            yield path


class ModuleContractTests(unittest.TestCase):
    def test_contract_lists_every_consumed_module_with_all_fields(self):
        contract = mc.load_contract()
        ids = [item["module_id"] for item in contract["modules"]]
        self.assertIn("kylinmask", ids)
        self.assertIn("kylinocr-core", ids)
        self.assertIn("onnxruntime", ids)
        for item in contract["modules"]:
            for field in mc.REQUIRED_FIELDS:
                self.assertTrue(item.get(field), "%s lacks %s" % (
                    item["module_id"], field))
            self.assertTrue(item["platform_slices"])

    def test_no_field_points_to_a_system_library_directory(self):
        text = mc.CONTRACT_PATH.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_DIRS:
            self.assertNotIn(forbidden, text)

    def test_contract_version_matches_declared_dependency(self):
        manifest = (ROOT / "kylinartifacts.json").read_text(encoding="utf-8")
        lock = (ROOT / "kylinartifacts.lock").read_text(encoding="utf-8")
        module = mc.module_by_id("kylinmask")
        self.assertIn("v0.1.0-rc4", module["version_pin"])
        self.assertIn('"version": "v0.1.0-rc4"', manifest)
        self.assertIn('"version": "v0.1.0-rc4"', lock)

    def test_native_file_names_cover_every_platform_slice(self):
        self.assertEqual(mc.native_file_name("kylinmask", "windows-x64"),
                         "kylinmask.dll")
        self.assertIn("kylin_ocr.dll",
                      mc.native_file_names("kylinocr-core", "windows-x64"))
        self.assertIn("libkylin_ocr.so",
                      mc.native_file_names("kylinocr-core", "linux-x64"))
        self.assertIn("onnxruntime.dll",
                      mc.native_file_names("onnxruntime", "windows-x64"))
        self.assertIn("libonnxruntime.so",
                      mc.native_file_names("onnxruntime", "linux-x64"))

    def test_clean_env_removes_every_module_location_variable(self):
        base = {key: "/injected" for key in mc.MODULE_LOCATION_VARS}
        base["CGO_CFLAGS"] = "-Ibuild"
        clean = mc.clean_env(base)
        for key in mc.MODULE_LOCATION_VARS:
            self.assertNotIn(key, clean)
        self.assertEqual(clean["CGO_CFLAGS"], "-Ibuild")

    def test_stage_modules_stages_both_modules_with_sha256(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            root = Path(temp)
            mask_root = root / "vendor" / "kylinmask"
            (mask_root / "lib").mkdir(parents=True)
            (mask_root / "lib" / "kylinmask.dll").write_bytes(b"mask")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "kylin_ocr.dll").write_bytes(b"ocr")
            staged = mc.stage_modules(root / "stage", "windows-x64", bin_dir,
                                      mask_root)
            self.assertTrue(staged["modules"]["kylinmask"]["path"].is_file())
            self.assertEqual(staged["modules"]["kylinmask"]["sha256"],
                             mc.sha256_file(mask_root / "lib" / "kylinmask.dll"))
            self.assertTrue(staged["modules"]["kylinocr-core"]["path"].is_file())
            self.assertEqual(staged["modules"]["kylinocr-core"]["sha256"],
                             mc.sha256_file(bin_dir / "kylin_ocr.dll"))

    def test_stage_modules_accepts_multiconfig_bin_directory(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            root = Path(temp)
            mask_root = root / "vendor" / "kylinmask"
            (mask_root / "lib").mkdir(parents=True)
            (mask_root / "lib" / "kylinmask.dll").write_bytes(b"mask")
            bin_dir = root / "bin" / "Release"
            bin_dir.mkdir(parents=True)
            (bin_dir / "kylin_ocr.dll").write_bytes(b"ocr")
            staged = mc.stage_modules(root / "stage", "windows-x64", root / "bin",
                                      mask_root)
            self.assertTrue(staged["modules"]["kylinocr-core"]["path"].is_file())
            self.assertEqual(staged["modules"]["kylinocr-core"]["sha256"],
                             mc.sha256_file(bin_dir / "kylin_ocr.dll"))

    def test_stage_modules_stages_declared_onnx_runtime_with_sha256(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            root = Path(temp)
            mask_root = root / "vendor" / "kylinmask"
            (mask_root / "lib").mkdir(parents=True)
            (mask_root / "lib" / "kylinmask.dll").write_bytes(b"mask")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "kylin_ocr.dll").write_bytes(b"ocr")
            ort_dir = root / "ort"
            ort_dir.mkdir()
            (ort_dir / "onnxruntime.dll").write_bytes(b"ort")
            (ort_dir / "onnxruntime_providers_shared.dll").write_bytes(b"providers")
            real_module_by_id = mc.module_by_id

            def without_pins(module_id, path=None):
                item = real_module_by_id(module_id, path)
                if module_id == "onnxruntime":
                    item = dict(item)
                    item["expected_sha256"] = {}
                return item

            with mock.patch.object(mc, "module_by_id", side_effect=without_pins):
                staged = mc.stage_modules(root / "stage", "windows-x64", bin_dir,
                                          mask_root, onnx_libdir=ort_dir)
            ort = staged["modules"]["onnxruntime"]
            self.assertEqual([item["path"].name for item in ort["files"]],
                             ["onnxruntime.dll", "onnxruntime_providers_shared.dll"])
            self.assertEqual(ort["sha256"], mc.sha256_file(ort_dir / "onnxruntime.dll"))
            bundle = staged["bundle_dir"]
            self.assertTrue((bundle / "onnxruntime_providers_shared.dll").is_file())

    def test_stage_modules_rejects_a_tampered_onnx_runtime(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            root = Path(temp)
            mask_root = root / "vendor" / "kylinmask"
            (mask_root / "lib").mkdir(parents=True)
            (mask_root / "lib" / "kylinmask.dll").write_bytes(b"mask")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "kylin_ocr.dll").write_bytes(b"ocr")
            ort_dir = root / "ort"
            ort_dir.mkdir()
            (ort_dir / "onnxruntime.dll").write_bytes(b"tampered")
            real_module_by_id = mc.module_by_id

            def with_bad_pin(module_id, path=None):
                item = real_module_by_id(module_id, path)
                if module_id == "onnxruntime":
                    item = dict(item)
                    item["expected_sha256"] = {
                        "windows-x64": {"onnxruntime.dll": "0" * 64}}
                return item

            with mock.patch.object(mc, "module_by_id", side_effect=with_bad_pin):
                with self.assertRaises(ValueError) as caught:
                    mc.stage_modules(root / "stage", "windows-x64", bin_dir,
                                     mask_root, onnx_libdir=ort_dir)
            self.assertIn("onnxruntime digest mismatch", str(caught.exception))

    def test_verify_expected_digest_enforces_the_contract_pin(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            source = Path(temp) / "libonnxruntime.so"
            source.write_bytes(b"pinned")
            digest = mc.sha256_file(source)
            real_module_by_id = mc.module_by_id

            def pinned(module_id, path=None):
                item = real_module_by_id(module_id, path)
                if module_id == "onnxruntime":
                    item = dict(item)
                    item["expected_sha256"] = {
                        "ohos-arm64": {"libonnxruntime.so": digest}}
                return item

            with mock.patch.object(mc, "module_by_id", side_effect=pinned):
                self.assertEqual(mc.verify_expected_digest(
                    "onnxruntime", "ohos-arm64", source), digest)
                source.write_bytes(b"tampered")
                with self.assertRaises(ValueError) as caught:
                    mc.verify_expected_digest(
                        "onnxruntime", "ohos-arm64", source)
            self.assertIn("onnxruntime digest mismatch", str(caught.exception))
            self.assertIn(digest, str(caught.exception))

    def test_missing_module_is_actionable(self):
        with tempfile.TemporaryDirectory(prefix="kylinocr-module-test-") as temp:
            root = Path(temp)
            (root / "vendor" / "kylinmask" / "lib").mkdir(parents=True)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "kylin_ocr.dll").write_bytes(b"ocr")
            with self.assertRaises(FileNotFoundError) as caught:
                mc.stage_modules(root / "stage", "windows-x64", bin_dir,
                                 root / "vendor" / "kylinmask")
            self.assertIn("kylinmask_unavailable", str(caught.exception))
            self.assertIn("scripts/build.py build", str(caught.exception))

    def test_sources_and_ci_do_not_set_module_location_variables(self):
        # CMake cache variables are build inputs, not environment contracts: a
        # `-DKYLINMASK_ROOT=...` line is intentionally not an offender here.
        assignment_patterns = tuple(
            re.compile(pattern.format(key=re.escape(key)))
            for key in mc.MODULE_LOCATION_VARS
            for pattern in (
                r"\bexport\s+{key}\s*=",
                r"\bset\s+\"?{key}=",
                r"\bos\.environ\s*\[\s*['\"]{key}['\"]\s*\]\s*=",
                r"\bos\.environ\s*\.get\(\s*['\"]{key}['\"]",
                r"\bos\.environ\s*\.setdefault\(\s*['\"]{key}['\"]",
                r"\bprocess\.env\.{key}\b",
                r"\bPlatform\.environment\s*\[\s*['\"]{key}['\"]",
                r"\benv\s*\[\s*['\"]{key}['\"]\s*\]\s*=",
                r"\boverrides\s*\[\s*['\"]{key}['\"]\s*\]\s*=",
                r"\$\{{\s*{key}(?::-|\:\+)?",
                r"(?<!-D)\b{key}\s*=",
            )
        )
        offenders = []
        paths = list(source_files())
        paths += sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        paths += sorted((ROOT / ".woodpecker").glob("*.yaml"))
        for path in paths:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            for number, line in enumerate(lines, 1):
                stripped = line.strip()
                if (stripped.startswith("#") or stripped.startswith("//")
                        or stripped.startswith("rem ") or stripped.startswith("*")):
                    continue
                for pattern in assignment_patterns:
                    if pattern.search(line):
                        offenders.append("%s:%d sets/reads a module-location variable"
                                         % (path.relative_to(ROOT), number))
                        break
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_editable_docs_do_not_keep_retired_module_env_contract(self):
        checked = (
            (ROOT / "AGENTS.md",
             "PART 2 — REPO-SPECIFIC GUIDELINES",
             ("KYLINMASK_DIR", "KYLIN_OCR_LIB_DIR")),
            (ROOT / "core" / "local" / "models" / "v6" / "small" / "README.md",
             None,
             ("KYLIN_OCR_ORT_LIBDIR", "~/dev-tools/onnxruntime")),
        )
        for path, part2_marker, stale in checked:
            text = path.read_text(encoding="utf-8")
            if part2_marker:
                self.assertIn(part2_marker, text)
                text = text.split(part2_marker, 1)[1]
            for needle in stale:
                self.assertNotIn(needle, text, "%s still documents %s" % (
                    path.relative_to(ROOT), needle))


if __name__ == "__main__":
    unittest.main()
