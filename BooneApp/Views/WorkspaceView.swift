import SwiftUI
import UniformTypeIdentifiers

/// Editable workspace: import uploads, edit source/config, AI proposals, and start real builds.
struct WorkspaceView: View {
    @EnvironmentObject private var workspaceVM: WorkspaceViewModel
    @EnvironmentObject private var buildsVM: BuildsViewModel
    @EnvironmentObject private var uploadVM: UploadViewModel

    @State private var goal = "Inspect project, fix build readiness issues, and update display name if needed."
    @State private var displayName = ""
    @State private var bundleId = ""
    @State private var version = ""
    @State private var buildNumber = ""
    @State private var minIos = ""
    @State private var showAssetImporter = false
    @State private var assetPath = ""
    @State private var signedBuild = false

    var body: some View {
        NavigationStack {
            List {
                if let error = workspaceVM.errorMessage {
                    Section {
                        Text(error).foregroundStyle(.red).font(.caption)
                    }
                }
                if let status = workspaceVM.statusMessage {
                    Section {
                        Text(status).font(.caption).foregroundStyle(.secondary)
                    }
                }

                Section("Projects") {
                    if workspaceVM.projects.isEmpty {
                        Text("Import an upload from Dashboard → Upload & Inspect, or generate a project below.")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(workspaceVM.projects) { project in
                            Button {
                                Task { await workspaceVM.selectProject(project.projectId) }
                            } label: {
                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(project.name).font(.headline)
                                        Text("\(project.packageKind) · \(project.bundleId.isEmpty ? "no bundle id" : project.bundleId)")
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    if workspaceVM.selectedProject?.projectId == project.projectId {
                                        Image(systemName: "checkmark.circle.fill")
                                            .foregroundStyle(.tint)
                                    }
                                }
                            }
                        }
                    }

                    Button {
                        Task {
                            _ = await workspaceVM.createGeneratedProject(
                                appName: "Boone Generated",
                                bundleId: "com.boone.generated",
                                minimumIOS: "17.0",
                                screens: [("HomeView", "Home")]
                            )
                        }
                    } label: {
                        Label("Generate Xcode Project", systemImage: "plus.rectangle.on.folder")
                    }
                }

                if let project = workspaceVM.selectedProject {
                    Section("Capabilities") {
                        if let caps = project.capabilities {
                            LabeledContent("Source", value: caps.sourceAvailable ? "Available" : "Missing")
                            LabeledContent("Rebuildable", value: caps.rebuildable ? "Yes" : "No")
                            LabeledContent("Patchable", value: caps.patchPossible ? "Yes" : "Limited")
                            ForEach(caps.limitations, id: \.self) { note in
                                Text("• \(note)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        } else {
                            Text(project.packageKind)
                        }
                    }

                    Section("Configuration") {
                        TextField("Display Name", text: $displayName)
                        TextField("Bundle ID", text: $bundleId)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        TextField("Version", text: $version)
                        TextField("Build Number", text: $buildNumber)
                        TextField("Minimum iOS", text: $minIos)
                        Button("Save Configuration (snapshot)") {
                            Task {
                                await workspaceVM.updateConfig(
                                    displayName: displayName,
                                    bundleId: bundleId,
                                    version: version,
                                    buildNumber: buildNumber,
                                    minIos: minIos
                                )
                            }
                        }
                        .disabled(workspaceVM.isBusy)
                    }

                    if project.capabilities?.sourceAvailable == true {
                        Section("Source Files") {
                            ForEach(workspaceVM.files.filter(\.editable).prefix(40)) { file in
                                Button(file.path) {
                                    Task { await workspaceVM.openFile(file.path) }
                                }
                                .foregroundStyle(file.path == workspaceVM.selectedFilePath ? Color.accentColor : .primary)
                            }
                            if !workspaceVM.selectedFilePath.isEmpty {
                                Text(workspaceVM.selectedFilePath)
                                    .font(.caption.monospaced())
                                    .foregroundStyle(.secondary)
                                TextEditor(text: $workspaceVM.selectedFileContent)
                                    .frame(minHeight: 180)
                                    .font(.system(.footnote, design: .monospaced))
                                Button("Save File (snapshot)") {
                                    Task { await workspaceVM.saveCurrentFile() }
                                }
                                .disabled(workspaceVM.isBusy)
                            }
                        }
                    } else {
                        Section("Binary IPA Patching") {
                            Text("No rebuildable source was found. Only Info.plist-style patches are offered.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Button("Apply IPA Metadata Patch") {
                                Task {
                                    await workspaceVM.patchIPA(
                                        displayName: displayName,
                                        bundleId: bundleId,
                                        version: version,
                                        buildNumber: buildNumber
                                    )
                                }
                            }
                            .disabled(workspaceVM.isBusy)
                            if let patched = workspaceVM.lastPatchedIPA {
                                Text("Patched \(patched.filename) · \(patched.sha256.prefix(16))…")
                                    .font(.caption2.monospaced())
                                Text(patched.note)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }

                    Section("Assets") {
                        TextField("Relative asset path (e.g. Assets.xcassets/AppIcon.appiconset/icon.png)", text: $assetPath)
                            .font(.caption)
                        Button("Replace Asset…") {
                            showAssetImporter = true
                        }
                        .disabled(assetPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }

                    Section("Snapshots & Audit") {
                        Button("Create Snapshot") {
                            Task { await workspaceVM.createSnapshot(label: "manual-iphone") }
                        }
                        ForEach(project.snapshots ?? []) { snap in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(snap.label).font(.subheadline)
                                    Text("\(snap.snapshotId.prefix(8)) · \(snap.createdAt)")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
                                Spacer()
                                Button("Restore") {
                                    Task { await workspaceVM.restoreSnapshot(snap.snapshotId) }
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                        ForEach(workspaceVM.auditLog.suffix(12).reversed()) { entry in
                            Text("\(entry.timestamp) · \(entry.actor) · \(entry.action)")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }

                    Section("AI Assistant") {
                        TextField("Goal", text: $goal, axis: .vertical)
                            .lineLimit(3...6)
                        Button("Propose Changes") {
                            Task { await workspaceVM.proposeAI(goal: goal) }
                        }
                        .disabled(workspaceVM.isBusy || goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                        if let proposal = workspaceVM.latestProposal {
                            Text(proposal.summary)
                                .font(.subheadline)
                            Text(proposal.note)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            ForEach(proposal.edits) { edit in
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(edit.type): \(edit.path ?? "(config)")")
                                        .font(.caption.bold())
                                    Text(edit.reason).font(.caption2)
                                    if let preview = edit.diffPreview, !preview.isEmpty {
                                        Text(preview)
                                            .font(.system(.caption2, design: .monospaced))
                                            .foregroundStyle(.secondary)
                                    }
                                }
                            }
                            Button("Apply Approved Proposal") {
                                Task { await workspaceVM.applyLatestProposal() }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(workspaceVM.isBusy)
                        }
                    }

                    Section("Build on macOS / Xcode") {
                        Toggle("Request signed IPA (requires secrets)", isOn: $signedBuild)
                        Button {
                            Task {
                                _ = await buildsVM.startWorkspaceBuild(
                                    projectId: project.projectId,
                                    scheme: project.scheme.isEmpty ? nil : project.scheme,
                                    signed: signedBuild
                                )
                            }
                        } label: {
                            if buildsVM.isStartingBuild || workspaceVM.isBusy {
                                ProgressView()
                            } else {
                                Label(
                                    project.capabilities?.rebuildable == true
                                        ? "Start Real Xcode Build"
                                        : "Queue Build (may fail without source)",
                                    systemImage: "hammer.fill"
                                )
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(buildsVM.isStartingBuild || workspaceVM.isBusy)

                        if let buildError = buildsVM.errorMessage {
                            Text(buildError).font(.caption).foregroundStyle(.red)
                        }
                        Text("Builds run on a macOS GitHub Actions runner or a claimed macOS worker. Success requires a real IPA artifact and verifier pass.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("Workspace")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await workspaceVM.loadProjects() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                }
            }
            .overlay {
                if workspaceVM.isBusy {
                    ProgressView().controlSize(.large)
                }
            }
            .task {
                await workspaceVM.loadProjects()
                syncConfigFields()
            }
            .onChange(of: workspaceVM.selectedProject?.projectId) { _, _ in
                syncConfigFields()
            }
            .fileImporter(
                isPresented: $showAssetImporter,
                allowedContentTypes: [.image, .data, .png, .jpeg],
                allowsMultipleSelection: false
            ) { result in
                if case let .success(urls) = result, let url = urls.first {
                    Task { await workspaceVM.replaceAsset(relPath: assetPath, fileURL: url) }
                }
            }
        }
    }

    private func syncConfigFields() {
        guard let project = workspaceVM.selectedProject else { return }
        displayName = project.displayName
        bundleId = project.bundleId
        version = project.version
        buildNumber = project.buildNumber
        minIos = project.minIos
    }
}

#Preview {
    WorkspaceView()
        .environmentObject(WorkspaceViewModel())
        .environmentObject(BuildsViewModel(buildService: BuildService()))
        .environmentObject(UploadViewModel())
}
