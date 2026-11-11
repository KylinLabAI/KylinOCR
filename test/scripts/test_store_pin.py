#!/usr/bin/env python3
"""Store-pin resolution contract (TODO-018).

The consumer stage must pin the digest the STORE recorded, not one computed from
the archive it just wrote (that would make `run_e2e`'s digest check a
tautology). `scripts/store_pin.py` reads the store manifest and returns exactly
one `(sha256, filename)` pair — or fails, naming what it searched.

These tests run over MOCK manifests in the system temp folder: the fixtures are
invented rows, not a real store checkout. They prove selection and fail-closed
behaviour; the real pull agreement is exercised separately against the store.

    python3 test/scripts/test_store_pin.py
"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "store_pin.py"

DIGEST = "09c9364e925b9508e9ca0d365dd6928fe18d5ea6689739e8a48ae9e9aafb603e"


def _load():
    spec = importlib.util.spec_from_file_location("kylinocr_store_pin", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


pin = _load()


def _asset(platform="linux-x64", filename=None, sha=DIGEST):
    return {
        "platform": platform,
        "filename": filename or "kylinocr-v0.1.0-rc1-%s.tar.gz" % platform,
        "sha256": sha,
        "layer": "core",
    }


def _manifest(assets, version="v0.1.0-rc1", product="kylinocr"):
    return [{"schema_version": 1, "product": product, "version": version,
             "git_tag": version, "release_type": "candidate",
             "assets": assets}]


class TestSelect(unittest.TestCase):
    def _expect_exit(self, manifest, product, version, platform):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                pin.select(manifest, product, version, platform)
        self.assertNotEqual(ctx.exception.code, 0)
        return err.getvalue()

    def test_picks_the_single_platform_asset(self):
        digest, filename = pin.select(_manifest([_asset()]), "kylinocr",
                                      "v0.1.0-rc1", "linux-x64")
        self.assertEqual(digest, DIGEST)
        self.assertEqual(filename, "kylinocr-v0.1.0-rc1-linux-x64.tar.gz")

    def test_version_matches_with_or_without_the_leading_v(self):
        for version in ("v0.1.0-rc1", "0.1.0-rc1"):
            digest, _ = pin.select(_manifest([_asset()]), "kylinocr", version,
                                   "linux-x64")
            self.assertEqual(digest, DIGEST)

    def test_arch_alias_resolves_to_the_store_slug(self):
        digest, _ = pin.select(_manifest([_asset()]), "kylinocr",
                               "v0.1.0-rc1", "linux-amd64")
        self.assertEqual(digest, DIGEST)

    def test_digest_is_lowercased(self):
        digest, _ = pin.select(_manifest([_asset(sha=DIGEST.upper())]),
                               "kylinocr", "v0.1.0-rc1", "linux-x64")
        self.assertEqual(digest, DIGEST)

    def test_unknown_product_fails_and_lists_what_exists(self):
        message = self._expect_exit(_manifest([_asset()]), "kylinmask",
                                    "v0.1.0-rc1", "linux-x64")
        self.assertIn("kylinmask", message)
        self.assertIn("kylinocr", message)

    def test_unknown_version_fails(self):
        message = self._expect_exit(_manifest([_asset()]), "kylinocr",
                                    "v0.1.0-rc2", "linux-x64")
        self.assertIn("v0.1.0-rc1", message)

    def test_unknown_platform_fails(self):
        message = self._expect_exit(_manifest([_asset()]), "kylinocr",
                                    "v0.1.0-rc1", "darwin-arm64")
        self.assertIn("linux-x64", message)

    def test_ambiguous_assets_fail_instead_of_guessing(self):
        rows = [_asset(), _asset(filename="kylinocr-v0.1.0-rc1-linux-x64.zip",
                                 sha="b" * 64)]
        message = self._expect_exit(_manifest(rows), "kylinocr", "v0.1.0-rc1",
                                    "linux-x64")
        self.assertIn("refusing to guess", message)

    def test_invalid_digest_fails_instead_of_pinning(self):
        for bad in ("", "not-a-digest", DIGEST[:-1]):
            message = self._expect_exit(_manifest([_asset(sha=bad)]),
                                        "kylinocr", "v0.1.0-rc1", "linux-x64")
            self.assertIn("refusing to pin", message)

    def test_missing_filename_fails(self):
        row = _asset()
        row["filename"] = ""
        message = self._expect_exit(_manifest([row]), "kylinocr",
                                    "v0.1.0-rc1", "linux-x64")
        self.assertIn("no filename", message)

    def test_unsafe_filename_fails(self):
        # The filename lands in $GITHUB_ENV; a newline or a path separator
        # would corrupt the consumer stage's environment.
        for bad in ("../escape.tar.gz", "name\nKYLIN_X=1", "/abs/path.tar.gz",
                    "dir/name.tar.gz"):
            row = _asset(filename=bad)
            message = self._expect_exit(_manifest([row]), "kylinocr",
                                        "v0.1.0-rc1", "linux-x64")
            self.assertIn("not a plain file name", message)

    def test_manifest_schema_drift_fails(self):
        message = self._expect_exit({"releases": []}, "kylinocr",
                                    "v0.1.0-rc1", "linux-x64")
        self.assertIn("release list", message)


class TestCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kylinocr-store-pin-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def _write(self, payload, name="manifest.json"):
        path = self.dir / name
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pin.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_prints_sha_and_filename(self):
        manifest = self._write(_manifest([_asset()]))
        code, out, err = self._run(["--manifest", str(manifest),
                                    "--product", "kylinocr",
                                    "--version", "v0.1.0-rc1",
                                    "--platform", "linux-x64"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip().split(), [DIGEST,
                                               "kylinocr-v0.1.0-rc1-linux-x64.tar.gz"])
        self.assertEqual(err, "")

    def _expect_exit(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                pin.main(argv)
        self.assertNotEqual(ctx.exception.code, 0)
        return err.getvalue()

    def test_missing_manifest_file_fails_with_the_path(self):
        path = self.dir / "absent.json"
        message = self._expect_exit(["--manifest", str(path),
                                     "--product", "kylinocr",
                                     "--version", "v0.1.0-rc1",
                                     "--platform", "linux-x64"])
        self.assertIn("absent.json", message)

    def test_invalid_json_fails(self):
        manifest = self._write("{ not json", name="broken.json")
        message = self._expect_exit(["--manifest", str(manifest),
                                     "--product", "kylinocr",
                                     "--version", "v0.1.0-rc1",
                                     "--platform", "linux-x64"])
        self.assertIn("not valid JSON", message)


if __name__ == "__main__":
    unittest.main()
