import SwiftUI

struct DashboardView: View {
    @EnvironmentObject private var uploadVM: UploadViewModel
    @EnvironmentObject private var buildsVM: BuildsViewModel
    @EnvironmentObject private var workspaceVM: WorkspaceViewModel

    @State private var health: HealthResponse?
    @State private var stats: StorageStats?
    @State private var signing: SigningStatus?
    @State private var isLoading = false
    @State private var errorMessage: String?

    private let service = WorkspaceService()

    var body: some View {
        NavigationStack {
            List {
                if let errorMessage {
                    Section {
                        VStack(alignment: .leading, spacing: 8) {
                            Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                                .foregroundStyle(.red)
                                .font(.subheadline)
                            Button("Retry") {
                                Task { await loadAll() }
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                }

                Section("Backend & Runner") {
                    if let health {
                        LabeledContent("Status", value: health.ok ? "Connected (\(health.version))" : "Degraded")
                        LabeledContent("GitHub Actions", value: health.githubConfigured ? "Configured" : "Not configured")
                        LabeledContent("AI Provider", value: health.aiProvider)
                        if let maxB = health.maxBytes {
                            LabeledContent("Max Upload", value: ByteCountFormatter.string(fromByteCount: maxB, countStyle: .file))
                        }
                        if let freeB = health.diskFreeBytes {
                            LabeledContent("Server Free Disk", value: ByteCountFormatter.string(fromByteCount: freeB, countStyle: .file))
                        }
                    } else if isLoading {
                        ProgressView("Connecting to Boone backend…")
                    } else {
                        Text("Not connected. Check backend URL and token in Settings.")
                            .foregroundStyle(.secondary)
                    }
                }

                Section("Upload & Inspect") {
                    NavigationLink {
                        UploadManagerView()
                    } label: {
                        Label("Import IPA, ZIP, or Xcode Project", systemImage: "arrow.up.doc")
                    }

                    if let stats {
                        LabeledContent("Stored Uploads", value: "\(stats.uploads) (\(ByteCountFormatter.string(fromByteCount: stats.bytesStored, countStyle: .file)))")
                        if let incomplete = stats.incompleteUploads, incomplete > 0 {
                            LabeledContent("Incomplete Uploads", value: "\(incomplete)")
                        }
                        Button("Clean Expired Uploads") {
                            Task {
                                await uploadVM.sweepExpired()
                                await loadAll()
                            }
                        }
                    }
                }

                Section("Signing") {
                    if let signing {
                        LabeledContent("Signed IPA Export", value: signing.signedReady ? "Ready" : "Missing Secrets")
                        LabeledContent("Unsigned IPA Export", value: "Available")
                        if !signing.missingSecrets.isEmpty {
                            Text("Missing: \(signing.missingSecrets.joined(separator: ", "))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    } else {
                        Text("Tap Refresh to check signing readiness.")
                            .foregroundStyle(.secondary)
                    }
                }

                Section("Recent Activity") {
                    LabeledContent("Workspace Projects", value: "\(workspaceVM.projects.count)")
                    LabeledContent("Build Jobs", value: "\(buildsVM.jobs.count) (\(buildsVM.runningCount) active)")
                }
            }
            .navigationTitle("Boone")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await loadAll() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                    .disabled(isLoading)
                }
            }
            .refreshable {
                await loadAll()
            }
            .task {
                await loadAll()
            }
        }
    }

    private func loadAll() async {
        isLoading = true
        errorMessage = nil
        do {
            async let h = service.fetchHealth()
            async let st = service.fetchStats()
            async let sg = service.fetchSigningStatus()
            health = try await h
            stats = try await st
            signing = try await sg
            await uploadVM.refreshUploads()
            await workspaceVM.loadProjects()
            await buildsVM.refresh()
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
