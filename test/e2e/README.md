# Cross-language OCR E2E contract

`run_e2e.py` is the single harness for the committed case set (`cases.py`),
fixtures (`fixtures.py`) and reviewed `golden.json`. It is invoked by
`python3 scripts/build.py test --e2e-langs <list>`; it is not a second build
entry point and never inlines a language toolchain command.

## Published-bytes contract fixture

`kylinartifacts.json` and `kylinartifacts.lock` are a committed contract fixture
and proof, not an input that `build.py` or `run_e2e.py` reads. They fix the
published `kylinocr` consumption slots and their real sha256 digests: the
manifest's `languages` expand into `<language>-any` slots, each host proof adds
its native `<os>-<arch>` slot, and `resolved` records the digest of each listed
asset. The values were copied from the store manifest; no digest is synthesised.

This fixture is intentionally scoped to the `kylinocr` slots. It does **not**
claim to contain the full transitive closure. The runtime `kylinmask` dependency
is proven separately by the root readiness gate over the root
`kylinartifacts.json` / `kylinartifacts.lock` and the local store/vendor bytes.
A change to this fixture's language set, slot set or resolved digest is a
contract declaration change, not a harness behaviour change.

## Non-interactive dependency bootstrap (TODO-027)

The root `deps` / `build` / `test` entries and `scripts/pull-kylinmask.py` prove
the committed lock from local bytes before invoking KyArt or Git. A proven tree
prints an explicit `skip kyart install` decision and makes no KyArt or Git invocation;
an unproven tree restores through a process-scoped empty Git
credential helper. `--force-install` restores even when ready, `--skip-install`
is a hard override, and the pair fails closed. A private mirror that genuinely
needs a configured helper may set `KYLIN_ALLOW_GUI_CRED=1`; that opt-out removes
only static empty helpers and retains real `GIT_CONFIG_*` pairs. Child output is
captured, redacted and replayed, and failures write a sanitized artifact under
the system temp directory.

CI uploads `${{ runner.temp }}/kylinocr/bootstrap-logs/` with `if: always()`
only from jobs that can create such a log; jobs that create no such log do not
declare that upload.

See the [non-interactive dependency bootstrap best practice](../../../../../KylinLab.OPC/KylinLab.OPC.Engineering/best_practice/non-interactive-dependency-bootstrap-keychain-popups.md)
for the shared contract. The link is contract-level and need not resolve on CI.
