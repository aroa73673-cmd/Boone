import Foundation

/// Service for inspection, workspace projects, file editing, snapshots, AI assistant,
/// signing status, and server health/settings.
final class WorkspaceService: Sendable {
    let api: BooneAPIClient

    init(api: BooneAPIClient = BooneAPIClient()) {
        self.api = api
    }

    // MARK: - System, Settings, Signing

    func fetchHealth() async throws -> HealthResponse {
        try await api.request(HealthResponse.self, path: "/api/health")
    }

    func fetchStats() async throws -> StorageStats {
        try await api.request(StorageStats.self, path: "/api/stats")
    }

    func fetchSettings() async throws -> ServerSettings {
        try await api.request(ServerSettings.self, path: "/api/settings")
    }

    func saveSettings(aiProvider: String, aiModel: String, ollamaHost: String, ttlHours: Double) async throws {
        _ = try await api.requestRawJSON(
            path: "/api/settings",
            method: "POST",
            jsonObject: [
                "ai_provider": aiProvider,
                "ai_model": aiModel,
                "ollama_host": ollamaHost,
                "ttl_hours": ttlHours,
            ]
        )
    }

    func fetchSigningStatus() async throws -> SigningStatus {
        try await api.request(SigningStatus.self, path: "/api/signing")
    }

    // MARK: - Inspection

    func analyzeUpload(uploadId: String) async throws -> AnalyzeResponse {
        let empty: [String: String] = [:]
        return try await api.request(AnalyzeResponse.self, path: "/api/uploads/\(uploadId)/analyze", method: "POST", body: empty)
    }

    func fetchReport(reportId: String) async throws -> PackageAnalysisReport {
        try await api.request(PackageAnalysisReport.self, path: "/api/reports/\(reportId)")
    }

    // MARK: - Workspace Projects

    func listProjects() async throws -> [WorkspaceProject] {
        try await api.request(WorkspaceProjectListResponse.self, path: "/api/workspace/projects").projects
    }

    func getProject(projectId: String) async throws -> WorkspaceProject {
        try await api.request(WorkspaceProject.self, path: "/api/workspace/projects/\(projectId)")
    }

    func importUpload(uploadId: String, name: String? = nil) async throws -> WorkspaceProject {
        var payload: [String: Any] = ["upload_id": uploadId]
        if let name, !name.isEmpty { payload["name"] = name }
        let data = try await api.requestRawJSON(path: "/api/workspace/projects/import", method: "POST", jsonObject: payload)
        return try BooneAPIClient.makeDecoder().decode(WorkspaceProject.self, from: data)
    }

    func createFromSpec(appName: String, bundleId: String, minimumIOS: String, screens: [(name: String, title: String)]) async throws -> WorkspaceProject {
        let screenList = screens.map { ["name": $0.name, "title": $0.title] }
        let data = try await api.requestRawJSON(
            path: "/api/workspace/projects",
            method: "POST",
            jsonObject: [
                "app_name": appName,
                "bundle_id": bundleId,
                "minimum_ios": minimumIOS,
                "screens": screenList,
            ]
        )
        return try BooneAPIClient.makeDecoder().decode(WorkspaceProject.self, from: data)
    }

    func deleteProject(projectId: String) async throws {
        _ = try await api.perform(try api.makeRequest(path: "/api/workspace/projects/\(projectId)", method: "DELETE"))
    }

    func listFiles(projectId: String) async throws -> [WorkspaceFileEntry] {
        try await api.request(WorkspaceFilesResponse.self, path: "/api/workspace/projects/\(projectId)/files").files
    }

    func readFile(projectId: String, path: String) async throws -> WorkspaceFileContent {
        let encoded = path.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? path
        return try await api.request(WorkspaceFileContent.self, path: "/api/workspace/projects/\(projectId)/file?path=\(encoded)")
    }

    func writeFile(projectId: String, path: String, content: String, reason: String = "Edited on iPhone") async throws {
        _ = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/file",
            method: "PUT",
            jsonObject: ["path": path, "content": content, "reason": reason]
        )
    }

    func updateConfig(
        projectId: String,
        displayName: String?,
        bundleId: String?,
        version: String?,
        buildNumber: String?,
        minIos: String?
    ) async throws -> WorkspaceProject {
        var payload: [String: Any] = [:]
        if let displayName, !displayName.isEmpty { payload["display_name"] = displayName }
        if let bundleId, !bundleId.isEmpty { payload["bundle_id"] = bundleId }
        if let version, !version.isEmpty { payload["version"] = version }
        if let buildNumber, !buildNumber.isEmpty { payload["build_number"] = buildNumber }
        if let minIos, !minIos.isEmpty { payload["min_ios"] = minIos }
        let data = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/config",
            method: "POST",
            jsonObject: payload
        )
        return try BooneAPIClient.makeDecoder().decode(WorkspaceProject.self, from: data)
    }

    func replaceAsset(projectId: String, path: String, data: Data) async throws {
        _ = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/asset",
            method: "POST",
            jsonObject: ["path": path, "content_base64": data.base64EncodedString()]
        )
    }

    func createSnapshot(projectId: String, label: String) async throws -> WorkspaceSnapshot {
        let data = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/snapshots",
            method: "POST",
            jsonObject: ["label": label]
        )
        return try BooneAPIClient.makeDecoder().decode(WorkspaceSnapshot.self, from: data)
    }

    func restoreSnapshot(projectId: String, snapshotId: String) async throws -> WorkspaceProject {
        let data = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/restore",
            method: "POST",
            jsonObject: ["snapshot_id": snapshotId]
        )
        return try BooneAPIClient.makeDecoder().decode(WorkspaceProject.self, from: data)
    }

    func fetchAuditLog(projectId: String) async throws -> [AuditLogEntry] {
        try await api.request(AuditLogResponse.self, path: "/api/workspace/projects/\(projectId)/audit").audit
    }

    func patchIPA(projectId: String, displayName: String?, bundleId: String?, version: String?, buildNumber: String?) async throws -> PatchedIPAResult {
        var payload: [String: Any] = [:]
        if let displayName, !displayName.isEmpty { payload["display_name"] = displayName }
        if let bundleId, !bundleId.isEmpty { payload["bundle_id"] = bundleId }
        if let version, !version.isEmpty { payload["version"] = version }
        if let buildNumber, !buildNumber.isEmpty { payload["build_number"] = buildNumber }
        let data = try await api.requestRawJSON(
            path: "/api/workspace/projects/\(projectId)/patch-ipa",
            method: "POST",
            jsonObject: payload
        )
        return try BooneAPIClient.makeDecoder().decode(PatchedIPAResult.self, from: data)
    }

    // MARK: - AI Assistant

    func proposeAIChanges(projectId: String, goal: String) async throws -> AIProposal {
        let data = try await api.requestRawJSON(
            path: "/api/ai/propose",
            method: "POST",
            jsonObject: ["project_id": projectId, "goal": goal]
        )
        return try BooneAPIClient.makeDecoder().decode(AIProposal.self, from: data)
    }

    func applyAIProposal(projectId: String, proposalId: String) async throws -> AIApplyResult {
        let data = try await api.requestRawJSON(
            path: "/api/ai/apply",
            method: "POST",
            jsonObject: ["project_id": projectId, "proposal_id": proposalId, "approved": true]
        )
        return try BooneAPIClient.makeDecoder().decode(AIApplyResult.self, from: data)
    }
}
