import Foundation

enum E2ECaseStatus: String, Sendable {
    case pass
    case fail
    case na
}

/// One case outcome. `detail` is the report's per-case JSON object, keyed to
/// what `test/e2e/golden.json` and `test/e2e/run_e2e.py` read.
struct E2ECaseResult: Identifiable, Sendable {
    let id: String
    let name: String
    let status: E2ECaseStatus
    let detail: JSONValue
    let error: String
}

enum E2ECase {
    /// Required for every non-cpp language. C09 is cpp-only, so it is never
    /// reported here (the harness rejects unknown ids and grades C09 as na).
    static let order = [
        "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
        "C10", "C11", "C12", "C17", "C18",
    ]

    static let fixtureNames = ["upright", "det", "page", "line", "mri", "page_cw180"]

    private static let names = [
        "C01": "load",
        "C02": "cls upright",
        "C03": "cls inverted",
        "C04": "det",
        "C05": "rec",
        "C06": "ocr",
        "C07": "rotate180",
        "C08": "error path",
        "C10": "concurrency",
        "C11": "ABI string",
        "C12": "max bound",
        "C17": "determinism",
        "C18": "caller-buffer ownership",
    ]

    static func name(for id: String) -> String {
        names[id] ?? id
    }
}

enum E2EError: LocalizedError {
    case fixtureMissing(String)
    case fixtureMalformed(String)
    case fixtureTruncated(String)
    case directoryUnavailable(key: String, bundleName: String)

    var errorDescription: String? {
        switch self {
        case .fixtureMissing(let path):
            return "fixture not found: \(path)"
        case .fixtureMalformed(let path):
            return "malformed fixture header: \(path)"
        case .fixtureTruncated(let path):
            return "truncated fixture: \(path)"
        case .directoryUnavailable(let key, let bundleName):
            return "no \(bundleName) directory: \(key) is unset or does not name a "
                + "directory, and the app bundle has no '\(bundleName)' folder "
                + "(pass \(key) at build time or launch with it set)"
        }
    }
}
