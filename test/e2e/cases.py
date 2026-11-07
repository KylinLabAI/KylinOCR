"""The canonical case set (plan §5). One definition, every language.

The harness owns the case inventory and requiredness; each sample reports the
cases it implements. A sample that omits a required case cannot pass, so a
wrapper cannot quietly narrow the contract.

Scopes:
  * `sample`   — implemented and measured by the language sample itself;
  * `pipeline` — a cross-cutting gate the harness evaluates across artifacts
                 (cross-language agreement, packaging, mobile). Not applicable
                 in Phase 0 and reported as `na`, never as a pass.
"""

CASES = [
    {"id": "C01", "name": "load", "scope": "sample"},
    {"id": "C02", "name": "cls upright (0°)", "scope": "sample"},
    {"id": "C03", "name": "cls inverted (180°)", "scope": "sample"},
    {"id": "C04", "name": "det", "scope": "sample"},
    {"id": "C05", "name": "rec", "scope": "sample"},
    {"id": "C06", "name": "ocr", "scope": "sample"},
    {"id": "C07", "name": "rotate180", "scope": "sample"},
    {"id": "C08", "name": "error path", "scope": "sample"},
    {"id": "C09", "name": "lifecycle/leak", "scope": "sample"},
    {"id": "C10", "name": "concurrency", "scope": "sample"},
    {"id": "C11", "name": "ABI string", "scope": "sample"},
    {"id": "C12", "name": "max bound", "scope": "sample"},
    {"id": "C13", "name": "cross-language agreement", "scope": "pipeline"},
    {"id": "C14", "name": "missing core -> hard error", "scope": "pipeline"},
    {"id": "C15", "name": "packaged consumption", "scope": "pipeline"},
    {"id": "C16", "name": "mobile surfaces", "scope": "pipeline"},
    {"id": "C17", "name": "determinism", "scope": "sample"},
    {"id": "C18", "name": "caller-buffer ownership", "scope": "sample"},
]

# Phase 0 exit gate (plan §7): C01–C12 + C17 on desktop. C18 arrives with the
# wrapper-parity work, and C13–C16 are pipeline gates for later phases.
PHASE0_REQUIRED = ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
                   "C09", "C10", "C11", "C12", "C17"]

# Every sample must report this set once all phases are in; until then the
# harness only enforces PHASE0_REQUIRED to keep the gate honest.
SAMPLE_REQUIRED = PHASE0_REQUIRED + ["C18"]

PIPELINE_REASONS = {
    "C13": "needs >= 2 language samples; Phase 0 ships one (cpp)",
    "C14": "evaluated by the packaged/consumer gate, not the in-tree sample",
    "C15": "needs a published asset; Phase 0 builds a local stage",
    "C16": "needs a mobile toolchain; not available on this host",
}


def case_ids():
    return [case["id"] for case in CASES]


def sample_cases():
    return [case for case in CASES if case["scope"] == "sample"]


def pipeline_cases():
    return [case for case in CASES if case["scope"] == "pipeline"]
