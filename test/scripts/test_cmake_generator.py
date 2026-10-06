#!/usr/bin/env python3
"""Regression tests for the CMake generator selection in `scripts/build.py`.

`cmake_generator_args()` picks Ninja only when the host can actually USE it. The
regression it exists for is a silent, host-visible one:

`shutil.which("ninja")` alone is not a usability test. cmake ships `ninja.exe`
inside its own bin directory, so on the Windows CI agent the binary appeared on
PATH and the probe flipped to True — in a step that never ran `vcvarsall.bat`, so
`INCLUDE` / `LIB` were unset. ninja drives cl.exe / rc.exe / link.exe directly and
needs exactly those, so the build died in CMake's own compiler check with
`CMAKE_MT-NOTFOUND` and `rc ... The system cannot find the file specified`, while
the platform default (MSBuild, which sets the toolchain up itself) built the same
commit green.

So the boundary worth pinning is: presence alone is never enough, and on Windows
an uninitialized developer environment must fall back to the default.

Stdlib only, no toolchain, no network, no build. Run it directly:

    python3 test/scripts/test_cmake_generator.py

It also runs at the end of `scripts/build.py test`, so CI exercises it on every run.
"""

import importlib.util
import io
import contextlib
import os
import sys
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
    spec = importlib.util.spec_from_file_location("kylinocr_build_script_gen", str(BUILD_SCRIPT))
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

# The MSVC developer environment as vcvarsall exports it. Both matter: ninja needs
# the header search path (INCLUDE) and the library search path (LIB).
MSVC_ENV = {"INCLUDE": r"C:\Program Files (x86)\Windows Kits\10\Include\10.0.26100.0",
            "LIB": r"C:\Program Files (x86)\Windows Kits\10\Lib\10.0.26100.0"}


class CmakeGeneratorTest(unittest.TestCase):
    """Drive the selector with a faked PATH / OS / environment."""

    def _select(self, *, ninja_present, system, env=None):
        """Return the generator args, with `shutil.which` and the OS faked.

        `env` is applied on top of a cleared copy of the real environment so a stray
        INCLUDE/LIB on the machine running this suite cannot decide the outcome.
        """
        full_env = {} if env is None else dict(env)
        buf = io.StringIO()
        with mock.patch.object(build.shutil, "which",
                               side_effect=lambda n: "/usr/bin/ninja" if (n == "ninja" and ninja_present) else None), \
             mock.patch.object(build.platform_mod, "system", return_value=system), \
             mock.patch.dict(os.environ, full_env, clear=True), \
             contextlib.redirect_stdout(buf):
            args = build.cmake_generator_args()
        return args, buf.getvalue()

    # ── the regression: ninja present, MSVC env absent ────────────────────────

    def test_windows_ninja_without_msvc_env_falls_back(self):
        """THE bug. cmake's bundled ninja.exe on PATH must not be taken as usable.

        This is the pipeline #36 shape: the Windows agent resolves ninja out of the
        cmake bin dir, never runs vcvarsall, and the build dies in the compiler check.
        """
        args, out = self._select(ninja_present=True, system="Windows", env={})
        self.assertEqual(args, [], "a bare ninja.exe must not select -G Ninja on Windows")
        self.assertIn("MSVC developer environment is not", out)
        self.assertIn("falling back", out)

    def test_windows_ninja_with_partial_msvc_env_still_falls_back(self):
        """A half-initialized env is as broken as none: INCLUDE without LIB cannot link."""
        for env in ({"INCLUDE": MSVC_ENV["INCLUDE"]}, {"LIB": MSVC_ENV["LIB"]}):
            with self.subTest(env=sorted(env)):
                args, _ = self._select(ninja_present=True, system="Windows", env=env)
                self.assertEqual(args, [])

    def test_windows_ninja_with_msvc_env_selects_ninja(self):
        """A properly initialized dev env IS usable — the fallback must not be blanket."""
        args, out = self._select(ninja_present=True, system="Windows", env=MSVC_ENV)
        self.assertEqual(args, ["-G", "Ninja"])
        self.assertIn("cmake generator: Ninja", out)

    # ── the pre-existing case the fallback must not regress ──────────────────

    def test_absent_ninja_uses_platform_default(self):
        """No ninja at all: `-G Ninja` would fail to configure outright (macOS agent)."""
        args, out = self._select(ninja_present=False, system="Darwin", env={})
        self.assertEqual(args, [])
        self.assertIn("ninja not on PATH", out)

    def test_non_windows_ignores_msvc_env_entirely(self):
        """The MSVC probe is Windows-only — a macOS/Linux INCLUDE must not disable Ninja."""
        args, _ = self._select(ninja_present=True, system="Darwin", env={})
        self.assertEqual(args, ["-G", "Ninja"])
        args, _ = self._select(ninja_present=True, system="Linux", env={})
        self.assertEqual(args, ["-G", "Ninja"])


if __name__ == "__main__":
    unittest.main(verbosity=2)