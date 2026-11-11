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
    {"id": "C19", "name": "ABI contract", "scope": "pipeline"},
]

# Phase 0 exit gate (plan §7): C01–C12 + C17 on desktop. C18 arrives with the
# wrapper-parity work, and C13–C16 are pipeline gates for later phases.
PHASE0_REQUIRED = ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
                   "C09", "C10", "C11", "C12", "C17"]

# Every sample must report this set once all phases are in. The harness enforces
# it per language through `required_for()` below.
SAMPLE_REQUIRED = PHASE0_REQUIRED + ["C18"]

# Plan §5.2 case-selection rule. The wrapper languages are not required to
# repeat C09 (lifecycle/leak): that measurement is a property of the core and
# is already owned by the cpp sample. Every language, cpp included, owns C18
# (caller-buffer / result-cap ownership) and, once it exposes det/rec (Phase 1),
# C04/C05/C10/C12.
WRAPPER_REQUIRED = ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
                    "C10", "C11", "C12", "C17", "C18"]


def required_for(lang):
    """Return the case ids a sample written in `lang` must report.

    cpp additionally owns C09; nothing else changes, so a language can never
    reduce its own obligations by leaving a case out of its report.
    """
    if lang == "cpp":
        return SAMPLE_REQUIRED
    return WRAPPER_REQUIRED


PIPELINE_REASONS = {
    "C13": "no peer language report supplied (pass --compare-with)",
    "C14": "evaluated by the harness probe, not by the sample",
    "C15": "no verified published artifact supplied (--published + pin); the local stage is a different path",
    "C16": "needs a device capture from a mobile platform",
}

# Plan §5.2 C16: "mobile surfaces" is satisfied only by the exact pairing of a
# binding with the platform it ships on. `dart` on windows-x64 is a desktop
# surface and must not be allowed to satisfy the mobile case.
MOBILE_SURFACES = {
    ("swift", "ios-arm64"),
    ("kotlin", "android-arm64"),
    ("dart", "android-arm64"),
    ("arkts", "ohos-arm64"),
}


def case_ids():
    return [case["id"] for case in CASES]


def sample_cases():
    return [case for case in CASES if case["scope"] == "sample"]


def pipeline_cases():
    return [case for case in CASES if case["scope"] == "pipeline"]
