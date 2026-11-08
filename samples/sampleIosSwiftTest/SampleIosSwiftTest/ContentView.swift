import SwiftUI

@MainActor
final class E2EViewModel: ObservableObject {
    @Published private(set) var results: [E2ECaseResult] = []
    @Published private(set) var summary = "No run yet."
    @Published private(set) var errorMessage: String?
    @Published private(set) var reportPath: String?
    @Published private(set) var isRunning = false

    func run() {
        guard !isRunning else { return }
        isRunning = true
        errorMessage = nil
        Task {
            let outcome = await Task.detached(priority: .userInitiated) {
                E2ERunner.runDefault()
            }.value
            finish(outcome)
        }
    }

    private func finish(_ outcome: E2ERunOutcome) {
        isRunning = false
        let report: E2EReport
        if let failure = outcome.failureMessage {
            results = []
            summary = "Run failed"
            errorMessage = failure
            report = E2EReport.failureReport(message: failure)
        } else {
            results = outcome.cases
            let passed = outcome.cases.filter { $0.status == .pass }.count
            summary = "\(passed)/\(outcome.cases.count) cases passed"
            if let failed = outcome.cases.first(where: { $0.status == .fail }) {
                errorMessage = "\(failed.id) \(failed.name): \(failed.error)"
            }
            report = E2EReport(cases: outcome.cases)
        }
        do {
            reportPath = try report.writeToDocuments().path
        } catch {
            reportPath = nil
            if errorMessage == nil {
                errorMessage = "could not write the report: \(error.localizedDescription)"
            }
        }
    }
}

struct ContentView: View {
    @StateObject private var model = E2EViewModel()

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(model.summary)
                        .font(.headline)
                    if let errorMessage = model.errorMessage {
                        Text(errorMessage)
                            .font(.caption)
                            .foregroundStyle(.red)
                    }
                    if let reportPath = model.reportPath {
                        Text(reportPath)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Section("Cases") {
                    ForEach(model.results) { result in
                        caseRow(result)
                    }
                }
            }
            .navigationTitle("KylinOCR E2E")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Run E2E") { model.run() }
                        .disabled(model.isRunning)
                }
            }
            .overlay {
                if model.isRunning {
                    ProgressView("Running…")
                        .padding()
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                }
            }
        }
    }

    private func caseRow(_ result: E2ECaseResult) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(result.id)
                    .font(.system(.subheadline, design: .monospaced))
                Text(result.name)
                Spacer()
                Text(result.status.rawValue.uppercased())
                    .font(.caption.bold())
                    .foregroundStyle(statusColor(result.status))
            }
            if !result.error.isEmpty {
                Text(result.error)
                    .font(.caption)
                    .foregroundStyle(.red)
            }
        }
    }

    private func statusColor(_ status: E2ECaseStatus) -> Color {
        switch status {
        case .pass: return .green
        case .fail: return .red
        case .na: return .secondary
        }
    }
}

#Preview {
    ContentView()
}
