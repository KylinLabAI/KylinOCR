# Unit suite

This peer suite is a discovery map, not a second case tree. Its cases stay in
their native homes so the existing runners keep finding them:

- `test/scripts/test_*.py` — stdlib regression scripts for the build script's own gates.
- `test/core/run_test.py` — native OCR engine regression entry (`regression` case list).

## Runner entries

- `python3 scripts/build.py test` — runs every `test/scripts/test_*.py` as part of the unified test gate.
- `python3 test/core/run_test.py regression` — fast pre-merge native regression.

No case was moved into this directory; adding one would duplicate the native
home rather than strengthen the suite.
