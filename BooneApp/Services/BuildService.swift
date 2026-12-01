import CryptoKit
import Foundation

struct StartBuildRequest: Encodable, Sendable {
    let targetType: String
    let appSlug: String?
    let projectId: String?
    let lane: String
    let scheme: String?
    let configuration: String
    let buildUnsigned: Bool
    let buildSigned: Bool
    let exportMethod: String
    let backend: String

    enum CodingKeys: String, CodingKey {
        case lane, scheme, configuration, backend
        case targetType = "target_type"
        case appSlug = "app_slug"
        case projectId = "project_id"
        case buildUnsigned = "build_unsigned"
        case buildSigned = "build_signed"
        case exportMethod = "export_method"
    }
}

/// Real build-job management talking to the Boone backend (`/api/builds`).
/// Contains zero simulated status changes or sample jobs.
final class BuildService: Sendable {
    private let api: BooneAPIClient

    init(api: BooneAPIClient = BooneAPIClient()) {
        self.api = api
    }

    func fetchBuilds() async throws -> BuildsListResponse {
        try await api.request(BuildsListResponse.self, path: "/api/builds")
    }

    func startBuild(_ request: StartBuildRequest) async throws -> BuildJob {
        try await api.request(BuildJob.self, path: "/api/builds", method: "POST", body: request)
    }

    func refreshBuild(buildId: String) async throws -> BuildJob {
        try await api.request(BuildJob.self, path: "/api/builds/\(buildId)?refresh=1")
    }

    func fetchLogs(buildId: String) async throws -> String {
        try await api.request(BuildLogsResponse.self, path: "/api/builds/\(buildId)/logs").logs
    }

    func cancelBuild(buildId: String) async throws -> BuildJob {
        let empty: [String: String] = [:]
        return try await api.request(BuildJob.self, path: "/api/builds/\(buildId)/cancel", method: "POST", body: empty)
    }

    func diagnoseBuild(buildId: String, projectId: String? = nil) async throws -> BuildLogDiagnosis {
        var payload: [String: Any] = ["build_id": buildId]
        if let projectId { payload["project_id"] = projectId }
        let data = try await api.requestRawJSON(path: "/api/ai/diagnose", method: "POST", jsonObject: payload)
        return try BooneAPIClient.makeDecoder().decode(BuildLogDiagnosis.self, from: data)
    }

    /// Streams the artifact to the app's Documents/BooneArtifacts folder and verifies its SHA-256 locally.
    func downloadArtifact(buildId: String, artifact: BuildArtifact) async throws -> URL {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first!
        let dir = docs.appendingPathComponent("BooneArtifacts", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = dir.appendingPathComponent("\(buildId.prefix(8))-\(artifact.name)")
        _ = try await api.downloadToFile(path: artifact.downloadPath, destinationURL: dest)

        let (localSha, localBytes) = try ChunkedUploadService.streamingSHA256(fileURL: dest)
        if !artifact.sha256.isEmpty && localSha.lowercased() != artifact.sha256.lowercased() {
            try? FileManager.default.removeItem(at: dest)
            throw BooneAPIError.serverError(status: 500, message: "Downloaded IPA SHA-256 verification failed (\(localSha) != \(artifact.sha256))")
        }
        if artifact.sizeBytes > 0 && localBytes != artifact.sizeBytes {
            try? FileManager.default.removeItem(at: dest)
            throw BooneAPIError.serverError(status: 500, message: "Downloaded IPA size mismatch (\(localBytes) != \(artifact.sizeBytes))")
        }
        return dest
    }
}
