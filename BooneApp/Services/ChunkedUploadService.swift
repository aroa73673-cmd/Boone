import CryptoKit
import Foundation

struct UploadProgressSnapshot: Sendable, Equatable {
    let uploadId: String
    let filename: String
    let bytesUploaded: Int64
    let totalBytes: Int64
    let currentChunk: Int
    let totalChunks: Int

    var fractionCompleted: Double {
        guard totalBytes > 0 else { return 0 }
        return min(1.0, Double(bytesUploaded) / Double(totalBytes))
    }
}

struct ChunkPlan: Sendable, Equatable {
    let chunkSize: Int
    let totalChunks: Int
    let totalBytes: Int64

    static func make(totalBytes: Int64, chunkSize: Int = 8 * 1024 * 1024) -> ChunkPlan {
        let clamped = max(1024, min(64 * 1024 * 1024, chunkSize))
        let count = totalBytes > 0 ? Int((totalBytes + Int64(clamped) - 1) / Int64(clamped)) : 0
        return ChunkPlan(chunkSize: clamped, totalChunks: count, totalBytes: totalBytes)
    }

    func byteRange(forChunk index: Int) -> (offset: UInt64, length: Int) {
        let offset = Int64(index) * Int64(chunkSize)
        let remaining = max(0, totalBytes - offset)
        let length = Int(min(Int64(chunkSize), remaining))
        return (UInt64(offset), length)
    }
}

private struct CreateUploadRequest: Encodable {
    let filename: String
    let size: Int64
    let ttl_hours: Int
    let chunk_size: Int
    let expected_sha256: String
}

private struct FinalizeUploadRequest: Encodable {
    let expected_sha256: String
}

/// Streams files of any size (350 MB, 500 MB, 1 GB, 2 GB+) chunk-by-chunk using FileHandle.
/// Never loads the whole file into memory. Supports pause, resume after interruption,
/// and per-chunk retry with SHA-256 integrity checks.
final class ChunkedUploadService: Sendable {
    private let api: BooneAPIClient

    init(api: BooneAPIClient = BooneAPIClient()) {
        self.api = api
    }

    /// Computes SHA-256 incrementally using 1 MiB reads so memory remains constant.
    static func streamingSHA256(fileURL: URL) throws -> (sha256: String, sizeBytes: Int64) {
        let handle = try FileHandle(forReadingFrom: fileURL)
        defer { try? handle.close() }
        var hasher = SHA256()
        var total: Int64 = 0
        let bufferSize = 1024 * 1024
        while true {
            let chunk = try handle.read(upToCount: bufferSize) ?? Data()
            if chunk.isEmpty { break }
            hasher.update(data: chunk)
            total += Int64(chunk.count)
        }
        let digest = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        return (digest, total)
    }

    func listUploads() async throws -> [UploadRecord] {
        try await api.request(UploadListResponse.self, path: "/api/uploads").uploads
    }

    func getUploadStatus(uploadId: String) async throws -> UploadRecord {
        try await api.request(UploadRecord.self, path: "/api/uploads/\(uploadId)")
    }

    func deleteUpload(uploadId: String) async throws {
        _ = try await api.perform(try api.makeRequest(path: "/api/uploads/\(uploadId)", method: "DELETE"))
    }

    func sweepExpired() async throws -> SweepResult {
        try await api.request(SweepResult.self, path: "/api/sweep", method: "POST")
    }

    /// Uploads or resumes a file. Pass `existingUploadId` to resume an interrupted transfer.
    func uploadFile(
        fileURL: URL,
        ttlHours: Int = 24,
        chunkSize: Int = 8 * 1024 * 1024,
        existingUploadId: String? = nil,
        shouldPause: @escaping @Sendable () -> Bool = { false },
        onSessionReady: @escaping @Sendable (String, Int) -> Void = { _, _ in },
        onProgress: @escaping @Sendable (UploadProgressSnapshot) -> Void
    ) async throws -> UploadRecord {
        let accessGranted = fileURL.startAccessingSecurityScopedResource()
        defer {
            if accessGranted { fileURL.stopAccessingSecurityScopedResource() }
        }

        let (fileDigest, totalBytes) = try Self.streamingSHA256(fileURL: fileURL)
        let filename = fileURL.lastPathComponent.isEmpty ? "upload.ipa" : fileURL.lastPathComponent

        let uploadId: String
        let activeChunkSize: Int
        let totalChunks: Int
        var receivedSet = Set<Int>()

        if let existingUploadId {
            let status = try await getUploadStatus(uploadId: existingUploadId)
            uploadId = status.uploadId
            activeChunkSize = status.chunkSize ?? chunkSize
            totalChunks = status.totalChunks ?? ChunkPlan.make(totalBytes: totalBytes, chunkSize: activeChunkSize).totalChunks
            receivedSet = Set(status.receivedChunks ?? [])
        } else {
            let slot = try await api.request(
                UploadSlotResponse.self,
                path: "/api/uploads",
                method: "POST",
                body: CreateUploadRequest(
                    filename: filename,
                    size: totalBytes,
                    ttl_hours: ttlHours,
                    chunk_size: chunkSize,
                    expected_sha256: fileDigest
                )
            )
            uploadId = slot.uploadId
            activeChunkSize = slot.chunkSize > 0 ? slot.chunkSize : chunkSize
            totalChunks = slot.totalChunks
        }

        onSessionReady(uploadId, activeChunkSize)

        let plan = ChunkPlan.make(totalBytes: totalBytes, chunkSize: activeChunkSize)
        var uploadedBytes: Int64 = 0
        for idx in receivedSet {
            uploadedBytes += Int64(plan.byteRange(forChunk: idx).length)
        }

        let handle = try FileHandle(forReadingFrom: fileURL)
        defer { try? handle.close() }

        for index in 0..<totalChunks {
            try Task.checkCancellation()
            if shouldPause() {
                return try await getUploadStatus(uploadId: uploadId)
            }
            if receivedSet.contains(index) { continue }

            let range = plan.byteRange(forChunk: index)
            try handle.seek(toOffset: range.offset)
            let chunkData = try handle.read(upToCount: range.length) ?? Data()
            let chunkSha = SHA256.hash(data: chunkData).map { String(format: "%02x", $0) }.joined()

            try await uploadChunkWithRetry(
                path: "/api/uploads/\(uploadId)/chunks/\(index)",
                data: chunkData,
                chunkSHA256: chunkSha
            )
            uploadedBytes += Int64(chunkData.count)
            onProgress(
                UploadProgressSnapshot(
                    uploadId: uploadId,
                    filename: filename,
                    bytesUploaded: uploadedBytes,
                    totalBytes: totalBytes,
                    currentChunk: index + 1,
                    totalChunks: totalChunks
                )
            )
        }

        return try await api.request(
            UploadRecord.self,
            path: "/api/uploads/\(uploadId)/finalize",
            method: "POST",
            body: FinalizeUploadRequest(expected_sha256: fileDigest)
        )
    }

    private func uploadChunkWithRetry(path: String, data: Data, chunkSHA256: String) async throws {
        let maxAttempts = 4
        var lastError: Error = BooneAPIError.network("unknown")
        for attempt in 1...maxAttempts {
            try Task.checkCancellation()
            do {
                _ = try await api.uploadChunk(path: path, data: data, chunkSHA256: chunkSHA256)
                return
            } catch let err as BooneAPIError {
                lastError = err
                if case let .serverError(status, _) = err, (400..<500).contains(status), status != 408, status != 429 {
                    throw err
                }
                if case .unauthorized = err { throw err }
            } catch {
                lastError = error
            }
            if attempt < maxAttempts {
                try await Task.sleep(nanoseconds: UInt64(attempt) * 700_000_000)
            }
        }
        throw lastError
    }
}
