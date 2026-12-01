import SwiftUI
import UniformTypeIdentifiers

struct UploadManagerView: View {
    @EnvironmentObject private var uploadVM: UploadViewModel
    @EnvironmentObject private var workspaceVM: WorkspaceViewModel

    @State private var showFileImporter = false
    @State private var selectedFileURL: URL?
    @State private var ttlHours = 24
    @State private var resumeTargetId: String?

    var body: some View {
        List {
            if let pending = uploadVM.pendingSession, !uploadVM.isUploading {
                Section("Interrupted Upload") {
                    Text(pending.filename.isEmpty ? pending.uploadId : pending.filename)
                        .font(.headline)
                    Text("The server kept the chunks that already arrived. Resume does not re-upload them.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Button("Resume Saved Upload") {
                        uploadVM.resumePendingUpload()
                    }
                    .buttonStyle(.borderedProminent)
                }
            }

            Section("Select IPA or Project ZIP") {
                Button {
                    resumeTargetId = nil
                    showFileImporter = true
                } label: {
                    Label(
                        selectedFileURL?.lastPathComponent ?? "Choose File (.ipa, .zip)",
                        systemImage: "doc.badge.plus"
                    )
                }

                Stepper("Keep for \(ttlHours) hours", value: $ttlHours, in: 1...720)

                if uploadVM.isUploading {
                    if let progress = uploadVM.progress {
                        ProgressView(value: progress.fractionCompleted) {
                            Text("Chunk \(progress.currentChunk)/\(progress.totalChunks)")
                        } currentValueLabel: {
                            Text("\(ByteCountFormatter.string(fromByteCount: progress.bytesUploaded, countStyle: .file)) / \(ByteCountFormatter.string(fromByteCount: progress.totalBytes, countStyle: .file))")
                        }
                    } else {
                        ProgressView("Preparing stream…")
                    }

                    HStack {
                        Button("Pause") {
                            uploadVM.pauseUpload()
                        }
                        .buttonStyle(.bordered)

                        Button("Cancel", role: .destructive) {
                            uploadVM.cancelUpload()
                        }
                        .buttonStyle(.bordered)
                    }
                } else if let fileURL = selectedFileURL {
                    Button("Upload & Verify SHA-256") {
                        uploadVM.startUpload(fileURL: fileURL, ttlHours: ttlHours)
                    }
                    .buttonStyle(.borderedProminent)
                }

                if let msg = uploadVM.statusMessage {
                    Text(msg)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if let err = uploadVM.errorMessage {
                    Text(err)
                        .font(.caption)
                        .foregroundStyle(.red)
                }
            }

            if let completed = uploadVM.lastCompletedUpload {
                Section("Completed Upload") {
                    LabeledContent("File", value: completed.filename)
                    LabeledContent("Size", value: ByteCountFormatter.string(fromByteCount: completed.sizeBytes, countStyle: .file))
                    if let sha = completed.sha256 {
                        Text("SHA-256: \(sha)")
                            .font(.caption2.monospaced())
                            .textSelection(.enabled)
                    }
                    Button {
                        Task { await uploadVM.analyze(uploadId: completed.uploadId) }
                    } label: {
                        if uploadVM.isAnalyzing {
                            ProgressView()
                        } else {
                            Label("Inspect Package", systemImage: "magnifyingglass")
                        }
                    }
                    Button {
                        Task { _ = await workspaceVM.importUpload(completed.uploadId) }
                    } label: {
                        Label("Open in Editable Workspace", systemImage: "folder.badge.plus")
                    }
                }
            }

            if let report = uploadVM.lastReport {
                Section("Latest Inspection") {
                    NavigationLink {
                        InspectionReportView(report: report)
                    } label: {
                        VStack(alignment: .leading) {
                            Text(report.app?.displayName ?? report.app?.bundleName ?? report.file?.name ?? "Report")
                                .font(.headline)
                            Text("\(report.packageKind ?? "package") · \(report.capabilities?.sourceAvailable == true ? "Source available" : "Binary IPA")")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }

            Section("Server Uploads") {
                if uploadVM.uploads.isEmpty {
                    Text("No active uploads on server.")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(uploadVM.uploads) { item in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(item.filename).font(.headline)
                                Spacer()
                                Text(item.state.capitalized)
                                    .font(.caption)
                                    .foregroundStyle(item.verified ? .green : .orange)
                            }
                            let recBytes = item.receivedBytes ?? item.sizeBytes
                            let decl = item.declaredSize ?? item.sizeBytes
                            Text("\(ByteCountFormatter.string(fromByteCount: recBytes, countStyle: .file)) / \(ByteCountFormatter.string(fromByteCount: decl, countStyle: .file))")
                                .font(.caption)
                                .foregroundStyle(.secondary)

                            HStack {
                                if item.verified {
                                    Button("Inspect") {
                                        Task { await uploadVM.analyze(uploadId: item.uploadId) }
                                    }
                                    .buttonStyle(.bordered)
                                    Button("Workspace") {
                                        Task { _ = await workspaceVM.importUpload(item.uploadId) }
                                    }
                                    .buttonStyle(.bordered)
                                } else {
                                    Button("Resume") {
                                        resumeTargetId = item.uploadId
                                        showFileImporter = true
                                    }
                                    .buttonStyle(.borderedProminent)
                                }
                                Button("Delete", role: .destructive) {
                                    Task { await uploadVM.deleteUpload(item.uploadId) }
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
        }
        .navigationTitle("Upload & Inspect")
        .refreshable {
            await uploadVM.refreshUploads()
        }
        .task {
            await uploadVM.refreshUploads()
        }
        .fileImporter(
            isPresented: $showFileImporter,
            allowedContentTypes: [
                UTType.zip,
                UTType(filenameExtension: "ipa") ?? .data,
                .data,
            ],
            allowsMultipleSelection: false
        ) { result in
            if case let .success(urls) = result, let first = urls.first {
                selectedFileURL = first
                if let resumeId = resumeTargetId {
                    uploadVM.startUpload(fileURL: first, ttlHours: ttlHours, resumeUploadId: resumeId)
                    resumeTargetId = nil
                }
            }
        }
    }
}
