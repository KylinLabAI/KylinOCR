import XCTest
@testable import SampleIosSwiftTest

final class SampleIosSwiftTestTests: XCTestCase {
    /// Running the whole suite once keeps the OCR-heavy cases from repeating for
    /// every per-case assertion.
    private static let runResult: Result<[E2ECaseResult], Error> = {
        do {
            return .success(try E2ERunner.makeDefault().runAll())
        } catch {
            return .failure(error)
        }
    }()

    private func caseResult(_ id: String,
                            file: StaticString = #filePath,
                            line: UInt = #line) -> E2ECaseResult? {
        switch Self.runResult {
        case .failure(let error):
            XCTFail("E2E runner could not start: \(error.localizedDescription)",
                    file: file, line: line)
            return nil
        case .success(let cases):
            guard let result = cases.first(where: { $0.id == id }) else {
                XCTFail("case \(id) is missing from the report", file: file, line: line)
                return nil
            }
            return result
        }
    }

    private func expectPass(_ id: String,
                            file: StaticString = #filePath,
                            line: UInt = #line) -> E2ECaseResult? {
        guard let result = caseResult(id, file: file, line: line) else { return nil }
        XCTAssertEqual(result.status, .pass,
                       "\(id) \(result.name): \(result.error)", file: file, line: line)
        return result
    }

    // MARK: one test per case

    func testC01Load() {
        guard let result = expectPass("C01") else { return }
        XCTAssertEqual(result.detail["libraries"]?.intValue ?? -1, 4)
        XCTAssertEqual(result.detail["symbols"]?.intValue ?? -1, 17)
        XCTAssertEqual(result.detail["failures"]?.arrayValue?.count ?? -1, 0)
    }

    func testC02ClsUpright() {
        guard let result = expectPass("C02") else { return }
        XCTAssertEqual(result.detail["orientation"]?.intValue ?? -1, 0)
    }

    func testC03ClsInverted() {
        guard let result = expectPass("C03") else { return }
        XCTAssertEqual(result.detail["orientation"]?.intValue ?? -1, 1)
    }

    func testC04Det() {
        guard let result = expectPass("C04") else { return }
        XCTAssertGreaterThanOrEqual(result.detail["count"]?.intValue ?? -1, 47)
        XCTAssertGreaterThanOrEqual(result.detail["minScore"]?.doubleValue ?? 0, 0.5)
        XCTAssertEqual(result.detail["inBounds"]?.boolValue ?? false, true)
    }

    func testC05Rec() {
        guard let result = expectPass("C05") else { return }
        let text = result.detail["text"]?.stringValue ?? ""
        XCTAssertFalse(text.isEmpty)
        XCTAssertGreaterThanOrEqual(result.detail["confidence"]?.doubleValue ?? 0, 0.5)
    }

    func testC06Ocr() {
        guard let result = expectPass("C06") else { return }
        let fixtures = result.detail["fixtures"]?.arrayValue ?? []
        XCTAssertEqual(fixtures.count, 3)
        for fixture in fixtures {
            let blocks = fixture["result"]?["blocks"]?.intValue ?? -1
            XCTAssertGreaterThanOrEqual(blocks, 1)
            XCTAssertFalse((fixture["result"]?["text"]?.stringValue ?? "").isEmpty)
        }
    }

    func testC07Rotate180() {
        guard let result = expectPass("C07") else { return }
        XCTAssertEqual(result.detail["bytes"]?.intValue ?? -1, 1_502_970)
    }

    func testC08ErrorPath() {
        guard let result = expectPass("C08") else { return }
        XCTAssertEqual(result.detail["ocrRefused"]?.boolValue ?? false, true)
        XCTAssertEqual(result.detail["detRefused"]?.boolValue ?? false, true)
    }

    func testC10Concurrency() {
        guard let result = expectPass("C10") else { return }
        XCTAssertGreaterThanOrEqual(result.detail["referenceBlocks"]?.intValue ?? -1, 48)
    }

    func testC11AbiString() {
        guard let result = expectPass("C11") else { return }
        let maxTextLen = result.detail["maxTextLen"]?.intValue ?? -1
        XCTAssertGreaterThan(maxTextLen, 0)
        XCTAssertLessThanOrEqual(maxTextLen, 1023)
    }

    func testC12MaxBound() {
        guard let result = expectPass("C12") else { return }
        XCTAssertLessThanOrEqual(result.detail["detCount"]?.intValue ?? 0, 1)
        XCTAssertFalse((result.detail["firstText"]?.stringValue ?? "").isEmpty)
    }

    func testC17Determinism() {
        guard let result = expectPass("C17") else { return }
        XCTAssertFalse((result.detail["text"]?.stringValue ?? "").isEmpty)
    }

    func testC18CallerBufferOwnership() {
        guard let result = expectPass("C18") else { return }
        XCTAssertEqual(result.detail["count"]?.intValue ?? -1, 3)
    }

    // MARK: report and link checks

    func testLinkedCoreSymbolsArePresent() {
        guard let result = expectPass("C01") else { return }
        XCTAssertEqual(result.detail["libraries"]?.intValue ?? -1, 4)
        XCTAssertEqual(result.detail["symbols"]?.intValue ?? -1, 17)
        XCTAssertEqual(result.detail["failures"]?.arrayValue?.count ?? -1, 0)
    }

    func testWritesReportAndRequiresAllCasesToPass() throws {
        let report: E2EReport
        switch Self.runResult {
        case .success(let cases):
            report = E2EReport(cases: cases)
        case .failure(let error):
            report = E2EReport.failureReport(error: error)
        }
        let url = try report.writeToDocuments()
        print("sampleIosSwiftTest report: \(url.path)")

        switch Self.runResult {
        case .failure(let error):
            XCTFail("E2E runner could not start: \(error.localizedDescription)")
        case .success(let cases):
            let byID = Dictionary(uniqueKeysWithValues: cases.map { ($0.id, $0) })
            for id in E2ECase.order {
                guard let result = byID[id] else {
                    XCTFail("case \(id) is missing from the report")
                    continue
                }
                XCTAssertEqual(result.status, .pass, "\(id) \(result.name): \(result.error)")
            }
            XCTAssertEqual(cases.count, E2ECase.order.count)
            XCTAssertEqual(report.passedCount, E2ECase.order.count)
        }
    }
}
