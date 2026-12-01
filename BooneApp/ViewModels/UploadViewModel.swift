import Foundation
#if canImport(UIKit)
import UIKit
#endif

/// Persists an in-progress upload so a backgrounded or killed app can resume
/// from the last committed chunk instead of starting over or corrupting the blob.
struct PendingUploadSession: Codable, Equatable {
    let uploadId: String
    let filename: String
    let bookmarkData: Data
    let totalBytes: Int64
    let chunkSize: Int
    let sha256: String
}

enum UploadSessionStore {
    private static var fileURL: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        let folder = base.appendingPathComponent("Boone", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent("pending-upload.json")
    }

    static func save(_ session: PendingUploadSession) {
        guard let data = try? JSONEncoder().encode(session) else { return }
        try? data.write(to: fileURL, options: .atomic)
    }

    static func load() -> PendingUploadSession? {
        guard let data = try? Data(contentsOf: fileURL) else { return nil }
        return try? JSONDecoder().decode(PendingUploadSession.self, from: data)
    }

    static func clear() {
        try? FileManager.default.removeItem(at: fileURL)
    }
}

/// Thread-safe pause flag shared with the upload worker without hopping to the main actor mid-chunk.
private final class UploadPauseFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var paused = false

    func requestPause() {
        lock.lock()
        paused = true
        lock.unlock()
    }

    func reset() {
        lock.lock()
        paused = false
        lock.unlock()
    }

    func isPaused() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return paused
    }
}

@MainActor
final class UploadViewModel: ObservableObject {
    @Published private(set) var uploads: [UploadRecord] = []
    @Published private(set) var isUploading: Bool = false
    @Published private(set) var progress: UploadProgressSnapshot?
    @Published private(set) var lastCompletedUpload: UploadRecord?
    @Published private(set) var lastReport: PackageAnalysisReport?
    @Published private(set) var isAnalyzing: Bool = false
    @Published var errorMessage: String?
    @Published var statusMessage: String?
    @Published private(set) var pendingSession: PendingUploadSession?

    private let uploadService: ChunkedUploadService
    private let workspaceService: WorkspaceService
    private var uploadTask: Task<Void, Never>?
    private let pauseFlag = UploadPauseFlag()
    #if canImport(UIKit)
    private var backgroundTaskID: UIBackgroundTaskIdentifier = .invalid
    #endif

    init(
        uploadService: ChunkedUploadService = ChunkedUploadService(),
        workspaceService: WorkspaceService = WorkspaceService()
    ) {
        self.uploadService = uploadService
        self.workspaceService = workspaceService
        self.pendingSession = UploadSessionStore.load()
    }

    /// Finish the chunk already in flight, then leave a resumable server record.
    func prepareForBackground() {
        guard isUploading else { return }
        pauseFlag.requestPause()
        statusMessage = "App backgrounded. The current chunk will finish, then you can resume."
        #if canImport(UIKit)
        if backgroundTaskID == .invalid {
            backgroundTaskID = UIApplication.shared.beginBackgroundTask(withName: "BooneChunkUpload") { [weak self] in
                Task { @MainActor in
                    self?.endBackgroundTask()
                }
            }
        }
        #endif
    }

    func resumePendingUpload() {
        guard let pending = pendingSession ?? UploadSessionStore.load() else { return }
        var stale = false
        guard let url = try? URL(
            resolvingBookmarkData: pending.bookmarkData,
            options: [],
            relativeTo: nil,
            bookmarkDataIsStale: &stale
        ) else {
            errorMessage = "The original file is no longer available. Choose it again to resume upload \(pending.uploadId)."
            return
        }
        startUpload(fileURL: url, resumeUploadId: pending.uploadId)
    }

    func refreshUploads() async {
        do {
            uploads = try await uploadService.listUploads()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func startUpload(fileURL: URL, ttlHours: Int = 24, resumeUploadId: String? = nil) {
        uploadTask?.cancel()
        pauseFlag.reset()
        isUploading = true
        errorMessage = nil
        statusMessage = "Hashing & preparing upload…"
        let pauseFlag = self.pauseFlag

        let accessed = fileURL.startAccessingSecurityScopedResource()
        let bookmark = try? fileURL.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil)
        if accessed { fileURL.stopAccessingSecurityScopedResource() }

        uploadTask = Task {
            do {
                let record = try await uploadService.uploadFile(
                    fileURL: fileURL,
                    ttlHours: ttlHours,
                    existingUploadId: resumeUploadId,
                    shouldPause: { pauseFlag.isPaused() },
                    onSessionReady: { [weak self] uploadId, chunkSize in
                        let savedBookmark = bookmark
                        let filename = fileURL.lastPathComponent
                        Task { @MainActor [weak self] in
                            guard let self, let savedBookmark else { return }
                            let session = PendingUploadSession(
                                uploadId: uploadId,
                                filename: filename,
                                bookmarkData: savedBookmark,
                                totalBytes: 0,
                                chunkSize: chunkSize,
                                sha256: ""
                            )
                            UploadSessionStore.save(session)
                            self.pendingSession = session
                        }
                    },
                    onProgress: { [weak self] snap in
                        Task { @MainActor [weak self] in
                            self?.progress = snap
                            self?.statusMessage = "Uploading chunk \(snap.currentChunk)/\(snap.totalChunks)"
                        }
                    }
                )
                if record.state == "complete" && record.verified {
                    lastCompletedUpload = record
                    UploadSessionStore.clear()
                    pendingSession = nil
                    statusMessage = "Upload complete & SHA-256 verified."
                } else {
                    statusMessage = "Upload paused at \(record.receivedBytes ?? 0) bytes. Resume keeps the received chunks."
                }
                await refreshUploads()
            } catch is CancellationError {
                statusMessage = "Upload cancelled. Received chunks stay on the server until you delete or resume."
            } catch {
                errorMessage = error.localizedDescription
                statusMessage = "Upload interrupted. Resume continues from the last verified chunk."
            }
            isUploading = false
            endBackgroundTask()
        }
    }

    private func endBackgroundTask() {
        #if canImport(UIKit)
        if backgroundTaskID != .invalid {
            UIApplication.shared.endBackgroundTask(backgroundTaskID)
            backgroundTaskID = .invalid
        }
        #endif
    }

    func pauseUpload() {
        pauseFlag.requestPause()
        statusMessage = "Pausing after active chunk…"
    }

    func cancelUpload() {
        uploadTask?.cancel()
        isUploading = false
        statusMessage = "Upload cancelled."
    }

    func deleteUpload(_ uploadId: String) async {
        do {
            try await uploadService.deleteUpload(uploadId: uploadId)
            await refreshUploads()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func sweepExpired() async {
        do {
            let res = try await uploadService.sweepExpired()
            statusMessage = "Swept \(res.removedCount) expired upload(s)."
            await refreshUploads()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func analyze(uploadId: String) async {
        isAnalyzing = true
        errorMessage = nil
        do {
            let resp = try await workspaceService.analyzeUpload(uploadId: uploadId)
            lastReport = resp.report
        } catch {
            errorMessage = error.localizedDescription
        }
        isAnalyzing = false
    }
}
