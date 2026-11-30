import SwiftUI

/// The Builds tab: recent CI jobs, filterable by status.
struct BuildsView: View {
    @EnvironmentObject private var viewModel: BuildsViewModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        VStack(alignment: .leading) {
                            Text("\(viewModel.succeededCount) succeeded")
                                .font(.headline)
                                .foregroundStyle(.green)
                            Text("\(viewModel.failedCount) failed")
                                .font(.subheadline)
                                .foregroundStyle(.red)
                        }
                        Spacer()
                        Button("Refresh") {
                            viewModel.refresh()
                        }
                        .buttonStyle(.bordered)
                        .disabled(viewModel.isRefreshing)
                    }
                }

                if viewModel.visibleJobs.isEmpty {
                    ContentUnavailableView(
                        "No builds match",
                        systemImage: "hammer",
                        description: Text("Clear the status filter to see every build.")
                    )
                } else {
                    ForEach(viewModel.visibleJobs) { job in
                        BuildJobRow(job: job)
                    }
                }
            }
            .navigationTitle("Builds")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button("All statuses") { viewModel.selectedStatus = nil }
                        ForEach(BuildStatus.allCases, id: \.self) { status in
                            Button(status.displayName) { viewModel.selectedStatus = status }
                        }
                    } label: {
                        Label("Filter by status", systemImage: "line.3.horizontal.decrease.circle")
                    }
                }
            }
            .refreshable {
                viewModel.refresh()
            }
        }
    }
}

private struct BuildJobRow: View {
    let job: BuildJob

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(job.appName)
                    .font(.headline)
                Spacer()
                BuildStatusBadge(status: job.status)
            }
            HStack(spacing: 12) {
                Label("Run #\(job.runNumber)", systemImage: "number")
                Label(job.isSigned ? "Signed IPA" : "Unsigned IPA", systemImage: job.isSigned ? "checkmark.seal" : "doc")
                Label("Xcode \(job.xcodeVersion)", systemImage: "hammer")
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            HStack {
                Text(job.startedAt.formatted(date: .abbreviated, time: .shortened))
                Text("·")
                Text(job.durationText)
            }
            .font(.caption)
            .foregroundStyle(.tertiary)
            if let reason = job.failureReason, job.status == .failed {
                Text(reason)
                    .font(.caption)
                    .foregroundStyle(.red)
            }
        }
        .padding(.vertical, 4)
    }
}

#Preview {
    BuildsView()
        .environmentObject(BuildsViewModel(buildService: BuildService()))
}
