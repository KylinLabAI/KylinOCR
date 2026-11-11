"""sampleWinPythonTest — thin Windows entry point over the Python sample.

`sampleMacPythonTest` is the single Python implementation (ctypes binding,
platform-aware core lookup). The plan names a Windows cell (plan §4.4); this
module delegates to that implementation instead of duplicating its case logic
(TODO-007).

`runpy` executes the canonical module with ``__name__ == "__main__"`` and its
own ``__file__``, so the canonical CLI, argument parsing and report path all
behave exactly as when it is started directly.
"""

import runpy
from pathlib import Path

_CANONICAL = (Path(__file__).resolve().parent.parent
              / "sampleMacPythonTest" / "main.py")

runpy.run_path(str(_CANONICAL), run_name="__main__")
