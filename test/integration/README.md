# Integration suite

This peer suite maps the component/interop layer to its existing native homes:

- `test/runners/conformance.py` — cross-language conformance orchestrator.
- `test/scripts/test_binding_coverage.py` — binding coverage gate.
- `test/scripts/test_abi_contract.py` — C ABI contract checks.

## Runner entry

- `python3 test/runners/conformance.py` — the single conformance entry; the two
  `test/scripts/` gates run under `python3 scripts/build.py test`.

Cases remain in `test/runners/` and `test/scripts/`; this directory only records
which layer owns them.
