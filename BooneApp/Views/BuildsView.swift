import SwiftUI

/// Builds tab backed by real `/api/builds` jobs, logs, cancel, and artifact download.
struct BuildsView: View {
    @EnvironmentObject private var viewModel: BuildsViewModel
    @EnvironmentObject private var appsVM: AppListViewModel

    @State private var selectedAppSlug = "boone"
    @State private var requestSigned = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("\(viewModel.succeededCount) succeeded · \(viewModel.failedCount) failed · \(viewModel.runningCount) active")
                                .font(.subheadline)
                            Text(viewModel.githubConfigured ? "GitHub Actions configured" : "GitHub Actions not configured on server")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if viewModel.isRefreshing {
                            ProgressView()
                        }
                    }
                    if let error = viewModel.errorMessage {
                        Text(error).font(.caption).foregroundStyle(.red)
                    }
                }

                Section("Start Registry Build") {
                    if appsVM.apps.isEmpty {
                        Text("Catalog not loaded. Open Apps and pull to refresh before starting a registry build.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        Picker("App", selection: $selectedAppSlug) {
                            ForEach(appsVM.apps, id: \.slug) { app in
                                Text(app.name).tag(app.slug)
                            }
                        }
                    }
                    Toggle("Signed IPA (requires secrets)", isOn: $requestSigned)
                    Button {
                        Task {
                            _ = await viewModel.startRegistryBuild(
                                appSlug: selectedAppSlug,
                                signed: requestSigned,
                                exportMethod: UserDefaults.standard.string(forKey: "boone.preferredExportMethod") ?? "ad-hoc"
                            )
                        }
                    } label: {
                        if viewModel.isStartingBuild {
                            ProgressView()
                        } else {
                            Label("Start Build", systemImage: "hammer.fill")
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(viewModel.isStartingBuild || appsVM.apps.isEmpty)
                }

                if viewModel.visibleJobs.isEmpty {
                    ContentUnavailableView(
                        "No builds yet",
                        systemImage: "hammer",
                        description: Text("Start a registry or workspace build. Status comes from the real backend, not sample data.")
                    )
                } else {
                    Section("Jobs") {
                        ForEach(viewModel.visibleJobs) { job in
                            NavigationLink {
                                BuildJobDetailView(job: job)
                            } label: {
                                BuildJobRow(job: job)
                            }
                        }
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
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await viewModel.refresh() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                }
            }
            .refreshable {
                await viewModel.refresh()
            }
            .task {
                if appsVM.apps.isEmpty {
                    await appsVM.reload()
                }
                if let first = appsVM.apps.first {
                    selectedAppSlug = first.slug
                }
                await viewModel.refresh()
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
                if job.runNumber > 0 {
                    Label("Run #\(job.runNumber)", systemImage: "number")
                } else {
                    Label(String(job.buildId.prefix(8)), systemImage: "number")
                }
                Label(job.buildSigned ? "Signed request" : "Unsigned", systemImage: job.buildSigned ? "checkmark.seal" : "doc")
                Label(job.runner, systemImage: "laptopcomputer")
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            HStack {
                Text((job.startedAt ?? job.createdAt).formatted(date: .abbreviated, time: .shortened))
                Text("·")
                Text(job.durationText)
                if !job.artifacts.isEmpty {
                    Text("·")
                    Text("\(job.artifacts.count) artifact(s)")
                }
            }
            .font(.caption)
            .foregroundStyle(.tertiary)
            if let reason = job.failureReason, job.status == .failed {
                Text(reason)
                    .font(.caption)
                    .foregroundStyle(.red)
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 4)
    }
}

struct BuildJobDetailView: View {
    @EnvironmentObject private var viewModel: BuildsViewModel
    let job: BuildJob

    private var liveJob: BuildJob {
        viewModel.jobs.first(where: { $0.buildId == job.buildId }) ?? job
    }

    var body: some View {
        List {
            Section("Status") {
                LabeledContent("State", value: liveJob.status.displayName)
                LabeledContent("Backend", value: liveJob.backend)
                LabeledContent("Target", value: liveJob.targetType)
                LabeledContent("Scheme", value: liveJob.scheme.isEmpty ? "—" : liveJob.scheme)
                LabeledContent("Xcode", value: liveJob.xcodeVersion)
                if let url = liveJob.githubRunURL, let link = URL(string: url) {
                    Link("Open GitHub run", destination: link)
                }
                if let reason = liveJob.failureReason {
                    Text(reason).foregroundStyle(.red).font(.caption)
                }
            }

            Section("Actions") {
                Button("Refresh Status") {
                    Task { await viewModel.refreshJob(liveJob.buildId) }
                }
                Button("Load Logs") {
                    Task { await viewModel.loadLogs(for: liveJob.buildId) }
                }
                Button("Diagnose Failure") {
                    Task { await viewModel.diagnoseBuild(liveJob.buildId, projectId: liveJob.projectId) }
                }
                if !liveJob.status.isTerminal {
                    Button("Cancel Build", role: .destructive) {
                        Task { await viewModel.cancelBuild(liveJob.buildId) }
                    }
                }
            }

            if let logs = viewModel.activeLogs[liveJob.buildId] {
                Section("Logs") {
                    Text(logs.suffix(8000))
                        .font(.system(.caption2, design: .monospaced))
                        .textSelection(.enabled)
                }
            }

            if let diag = viewModel.activeDiagnosis[liveJob.buildId] {
                Section("Diagnosis") {
                    Text("Provider: \(diag.provider)")
                    ForEach(diag.rootCauses, id: \.self) { cause in
                        Text("Cause: \(cause)").font(.caption)
                    }
                    ForEach(diag.suggestedFixes, id: \.self) { fix in
                        Text("Fix: \(fix)").font(.caption)
                    }
                    if let analysis = diag.aiAnalysis, !analysis.isEmpty {
                        Text(analysis).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }

            Section("Artifacts") {
                if liveJob.artifacts.isEmpty {
                    Text("No verified IPA artifacts yet. A job is successful only after the IPA exists and verification passes.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(liveJob.artifacts) { artifact in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(artifact.name).font(.headline)
                            Text("\(ByteCountFormatter.string(fromByteCount: artifact.sizeBytes, countStyle: .file)) · sha256 \(artifact.sha256.prefix(16))…")
                                .font(.caption2.monospaced())
                            Text(artifact.signed ? "Signed" : "Unsigned")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            let key = "\(liveJob.buildId):\(artifact.name)"
                            if let local = viewModel.downloadedArtifactURLs[key] {
                                Text("Saved: \(local.lastPathComponent)")
                                    .font(.caption)
                                    .foregroundStyle(.green)
                                ShareLink(item: local) {
                                    Label("Share / Save", systemImage: "square.and.arrow.up")
                                }
                            } else {
                                Button {
                                    Task { await viewModel.downloadArtifact(buildId: liveJob.buildId, artifact: artifact) }
                                } label: {
                                    if viewModel.downloadingArtifactKey == key {
                                        ProgressView()
                                    } else {
                                        Label("Download & Verify SHA-256", systemImage: "arrow.down.circle")
                                    }
                                }
                            }
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
        }
        .navigationTitle(String(liveJob.buildId.prefix(8)))
        .task {
            await viewModel.refreshJob(liveJob.buildId)
        }
    }
}

#Preview {
    BuildsView()
        .environmentObject(BuildsViewModel(buildService: BuildService()))
        .environmentObject(AppListViewModel(catalogService: AppCatalogService(), initialApps: AppItem.testFixtures))
}
