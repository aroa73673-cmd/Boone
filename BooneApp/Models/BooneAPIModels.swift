import Foundation

// MARK: - Health, Stats, Settings, Signing

struct HealthResponse: Codable, Sendable {
    let ok: Bool
    let version: String
    let analyzerVersion: String?
    let time: String
    let githubConfigured: Bool
    let aiProvider: String
    let authRequired: Bool
    let maxBytes: Int64?
    let defaultChunkSize: Int64?
    let diskFreeBytes: Int64?

    enum CodingKeys: String, CodingKey {
        case ok, version, time
        case analyzerVersion = "analyzer_version"
        case githubConfigured = "github_configured"
        case aiProvider = "ai_provider"
        case authRequired = "auth_required"
        case maxBytes = "max_bytes"
        case defaultChunkSize = "default_chunk_size"
        case diskFreeBytes = "disk_free_bytes"
    }
}

struct StorageStats: Codable, Sendable {
    let uploads: Int
    let incompleteUploads: Int?
    let bytesStored: Int64
    let reports: Int
    let maxBytesPerUpload: Int64
    let maxTotalBytes: Int64?
    let minFreeBytes: Int64?
    let diskFreeBytes: Int64?
    let diskTotalBytes: Int64?
    let ttlSeconds: Int

    enum CodingKeys: String, CodingKey {
        case uploads, reports
        case incompleteUploads = "incomplete_uploads"
        case bytesStored = "bytes_stored"
        case maxBytesPerUpload = "max_bytes_per_upload"
        case maxTotalBytes = "max_total_bytes"
        case minFreeBytes = "min_free_bytes"
        case diskFreeBytes = "disk_free_bytes"
        case diskTotalBytes = "disk_total_bytes"
        case ttlSeconds = "ttl_seconds"
    }
}

struct ServerSettings: Codable, Sendable {
    let repository: String?
    let githubConfigured: Bool
    let authRequired: Bool
    let ttlHours: Double
    let maxBytes: Int64
    let defaultChunkSize: Int64?
    let aiProvider: String
    let aiModel: String
    let ollamaHost: String
    let defaultExportMethod: String?
    let defaultBuildUnsigned: Bool?

    enum CodingKeys: String, CodingKey {
        case repository
        case githubConfigured = "github_configured"
        case authRequired = "auth_required"
        case ttlHours = "ttl_hours"
        case maxBytes = "max_bytes"
        case defaultChunkSize = "default_chunk_size"
        case aiProvider = "ai_provider"
        case aiModel = "ai_model"
        case ollamaHost = "ollama_host"
        case defaultExportMethod = "default_export_method"
        case defaultBuildUnsigned = "default_build_unsigned"
    }
}

struct SigningStatus: Codable, Sendable {
    let githubConfigured: Bool
    let signedReady: Bool
    let unsignedAvailable: Bool
    let secretsPresent: [String: Bool]
    let missingSecrets: [String]
    let checkError: String?
    let note: String

    enum CodingKeys: String, CodingKey {
        case note
        case githubConfigured = "github_configured"
        case signedReady = "signed_ready"
        case unsignedAvailable = "unsigned_available"
        case secretsPresent = "secrets_present"
        case missingSecrets = "missing_secrets"
        case checkError = "check_error"
    }
}

// MARK: - Catalog

struct CatalogResponse: Codable, Sendable {
    let defaultApp: String?
    let allowedRunners: [String]
    let apps: [CatalogAppEntry]

    enum CodingKeys: String, CodingKey {
        case defaultApp = "default_app"
        case allowedRunners = "allowed_runners"
        case apps
    }
}

struct CatalogAppEntry: Codable, Sendable {
    let slug: String
    let name: String
    let status: String
    let buildType: String
    let sourceMode: String
    let runner: String
    let scheme: String
    let bundleId: String

    enum CodingKeys: String, CodingKey {
        case slug, name, status, runner, scheme
        case buildType = "build_type"
        case sourceMode = "source_mode"
        case bundleId = "bundle_id"
    }
}

// MARK: - Uploads

struct UploadSlotResponse: Codable, Sendable {
    let uploadId: String
    let uploadUrl: String
    let chunkUrlTemplate: String?
    let finalizeUrl: String?
    let chunkSize: Int
    let totalChunks: Int
    let expiresAt: String
    let maxBytes: Int64

    enum CodingKeys: String, CodingKey {
        case uploadId = "upload_id"
        case uploadUrl = "upload_url"
        case chunkUrlTemplate = "chunk_url_template"
        case finalizeUrl = "finalize_url"
        case chunkSize = "chunk_size"
        case totalChunks = "total_chunks"
        case expiresAt = "expires_at"
        case maxBytes = "max_bytes"
    }
}

struct UploadRecord: Identifiable, Codable, Equatable, Sendable {
    var id: String { uploadId }
    let uploadId: String
    let filename: String
    let declaredSize: Int64?
    let createdAt: String?
    let expiresAt: String
    let state: String
    let sha256: String?
    let sizeBytes: Int64
    let receivedBytes: Int64?
    let verified: Bool
    let error: String?
    let chunkSize: Int?
    let totalChunks: Int?
    let receivedChunks: [Int]?
    let missingChunks: [Int]?

    enum CodingKeys: String, CodingKey {
        case filename, state, sha256, verified, error
        case uploadId = "upload_id"
        case declaredSize = "declared_size"
        case createdAt = "created_at"
        case expiresAt = "expires_at"
        case sizeBytes = "size_bytes"
        case receivedBytes = "received_bytes"
        case chunkSize = "chunk_size"
        case totalChunks = "total_chunks"
        case receivedChunks = "received_chunks"
        case missingChunks = "missing_chunks"
    }
}

struct UploadListResponse: Codable, Sendable {
    let uploads: [UploadRecord]
}

// MARK: - Inspection

struct AnalyzeResponse: Codable, Sendable {
    let reportId: String
    let report: PackageAnalysisReport

    enum CodingKeys: String, CodingKey {
        case reportId = "report_id"
        case report
    }
}

struct PackageCapabilities: Codable, Equatable, Sendable {
    let sourceAvailable: Bool
    let rebuildable: Bool
    let inspectOnly: Bool
    let patchPossible: Bool
    let limitations: [String]

    enum CodingKeys: String, CodingKey {
        case limitations
        case sourceAvailable = "source_available"
        case rebuildable
        case inspectOnly = "inspect_only"
        case patchPossible = "patch_possible"
    }
}

struct PackageAnalysisReport: Codable, Sendable {
    let schema: String
    let packageKind: String?
    let capabilities: PackageCapabilities?
    let file: ReportFileFacts?
    let archive: ReportArchiveFacts?
    let app: ReportAppFacts?
    let project: ReportProjectFacts?
    let binaries: [ReportBinaryEntry]?
    let frameworks: [ReportFrameworkEntry]?
    let provisioning: ReportProvisioning?
    let conclusions: [ReportConclusion]?
    let warnings: [String]?
    let errors: [String]?

    enum CodingKeys: String, CodingKey {
        case schema, file, archive, app, project, binaries, frameworks, provisioning, conclusions, warnings, errors
        case packageKind = "package_kind"
        case capabilities
    }
}

struct ReportFileFacts: Codable, Sendable {
    let name: String
    let sizeBytes: Int64
    let sizeHuman: String
    let sha256: String

    enum CodingKeys: String, CodingKey {
        case name, sha256
        case sizeBytes = "size_bytes"
        case sizeHuman = "size_human"
    }
}

struct ReportArchiveFacts: Codable, Sendable {
    let entries: Int?
    let uncompressedHuman: String?
    let safe: Bool?

    enum CodingKeys: String, CodingKey {
        case entries, safe
        case uncompressedHuman = "uncompressed_human"
    }
}

struct ReportAppFacts: Codable, Sendable {
    let bundleId: String?
    let bundleName: String?
    let displayName: String?
    let version: String?
    let build: String?
    let minimumVersion: String?
    let executable: String?

    enum CodingKeys: String, CodingKey {
        case version, build, executable
        case bundleId = "bundle_id"
        case bundleName = "bundle_name"
        case displayName = "display_name"
        case minimumVersion = "minimum_version"
    }
}

struct ReportProjectFacts: Codable, Sendable {
    let xcodeprojs: [String]?
    let workspaces: [String]?
    let schemes: [String]?
    let targets: [String]?
    let swiftVersion: String?
    let swiftFileCount: Int?
    let objcFileCount: Int?
    let dependencies: [String]?

    enum CodingKeys: String, CodingKey {
        case xcodeprojs, workspaces, schemes, targets, dependencies
        case swiftVersion = "swift_version"
        case swiftFileCount = "swift_file_count"
        case objcFileCount = "objc_file_count"
    }
}

struct ReportBinaryEntry: Identifiable, Codable, Sendable {
    var id: String { path }
    let path: String
    let sizeBytes: Int64
    let isFat: Bool
    let cpuNames: [String]
    let architectures: [ReportArchEntry]?

    enum CodingKeys: String, CodingKey {
        case path, architectures
        case sizeBytes = "size_bytes"
        case isFat = "is_fat"
        case cpuNames = "cpu_names"
    }
}

struct ReportArchEntry: Codable, Sendable {
    let cpu: String
    let bits: Int
    let filetype: String
    let entitlements: ReportEntitlements?
}

struct ReportEntitlements: Codable, Sendable {
    let keys: [String]?
}

struct ReportFrameworkEntry: Identifiable, Codable, Sendable {
    var id: String { path }
    let path: String
    let kind: String
}

struct ReportProvisioning: Codable, Sendable {
    let name: String?
    let uuid: String?
    let teamIdentifiers: [String]?
    let expirationDate: String?
    let expired: Bool?
    let deviceCount: Int?

    enum CodingKeys: String, CodingKey {
        case name, uuid, expired
        case teamIdentifiers = "team_identifiers"
        case expirationDate = "expiration_date"
        case deviceCount = "device_count"
    }
}

struct ReportConclusion: Identifiable, Codable, Sendable {
    var id: String { statement + evidence }
    let statement: String
    let basis: String
    let confidence: String
    let evidence: String
}

// MARK: - Workspace & AI

struct WorkspaceProject: Identifiable, Codable, Equatable, Sendable {
    var id: String { projectId }
    let projectId: String
    var name: String
    var packageKind: String
    var capabilities: PackageCapabilities?
    var bundleId: String
    var displayName: String
    var version: String
    var buildNumber: String
    var minIos: String
    var projectPath: String
    var workspacePath: String
    var scheme: String
    var schemes: [String]?
    var snapshots: [WorkspaceSnapshot]?
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case name, scheme, schemes, snapshots, version, capabilities
        case projectId = "project_id"
        case packageKind = "package_kind"
        case bundleId = "bundle_id"
        case displayName = "display_name"
        case buildNumber = "build_number"
        case minIos = "min_ios"
        case projectPath = "project_path"
        case workspacePath = "workspace_path"
        case updatedAt = "updated_at"
    }
}

struct WorkspaceProjectListResponse: Codable, Sendable {
    let projects: [WorkspaceProject]
}

struct WorkspaceFileEntry: Identifiable, Codable, Equatable, Sendable {
    var id: String { path }
    let path: String
    let sizeBytes: Int64
    let editable: Bool

    enum CodingKeys: String, CodingKey {
        case path, editable
        case sizeBytes = "size_bytes"
    }
}

struct WorkspaceFilesResponse: Codable, Sendable {
    let files: [WorkspaceFileEntry]
}

struct WorkspaceFileContent: Codable, Sendable {
    let path: String
    let sizeBytes: Int64
    let content: String
    let sha256: String

    enum CodingKeys: String, CodingKey {
        case path, content, sha256
        case sizeBytes = "size_bytes"
    }
}

struct WorkspaceSnapshot: Identifiable, Codable, Equatable, Sendable {
    var id: String { snapshotId }
    let snapshotId: String
    let label: String
    let actor: String
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case label, actor
        case snapshotId = "snapshot_id"
        case createdAt = "created_at"
    }
}

struct AuditLogEntry: Identifiable, Codable, Sendable {
    var id: String { timestamp + action }
    let timestamp: String
    let action: String
    let actor: String
}

struct AuditLogResponse: Codable, Sendable {
    let audit: [AuditLogEntry]
}

struct PatchedIPAResult: Codable, Sendable {
    let filename: String
    let sha256: String
    let sizeBytes: Int64
    let signed: Bool
    let note: String
    let downloadPath: String

    enum CodingKeys: String, CodingKey {
        case filename, sha256, signed, note
        case sizeBytes = "size_bytes"
        case downloadPath = "download_path"
    }
}

struct AIProposal: Identifiable, Codable, Sendable {
    var id: String { proposalId }
    let proposalId: String
    let projectId: String
    let provider: String
    let note: String
    let summary: String
    let edits: [AIProposedEdit]
    let buildCommands: [String]
    let requiresApproval: Bool

    enum CodingKeys: String, CodingKey {
        case provider, note, summary, edits
        case proposalId = "proposal_id"
        case projectId = "project_id"
        case buildCommands = "build_commands"
        case requiresApproval = "requires_approval"
    }
}

struct AIProposedEdit: Identifiable, Codable, Sendable {
    var id: String { (path ?? "config") + reason }
    let type: String
    let path: String?
    let reason: String
    let diffPreview: String?

    enum CodingKeys: String, CodingKey {
        case type, path, reason
        case diffPreview = "diff_preview"
    }
}

struct AIApplyResult: Codable, Sendable {
    let proposalId: String
    let applied: Bool
    let snapshotId: String
    let summary: String

    enum CodingKeys: String, CodingKey {
        case applied, summary
        case proposalId = "proposal_id"
        case snapshotId = "snapshot_id"
    }
}

struct BuildLogDiagnosis: Codable, Sendable {
    let provider: String
    let errorCount: Int
    let warningCount: Int
    let errors: [String]
    let rootCauses: [String]
    let suggestedFixes: [String]
    let aiAnalysis: String?

    enum CodingKeys: String, CodingKey {
        case provider, errors
        case errorCount = "error_count"
        case warningCount = "warning_count"
        case rootCauses = "root_causes"
        case suggestedFixes = "suggested_fixes"
        case aiAnalysis = "ai_analysis"
    }
}

// MARK: - Builds API

struct BuildsListResponse: Codable, Sendable {
    let githubConfigured: Bool
    let dispatchAvailable: Bool
    let repository: String?
    let jobs: [BuildJob]

    enum CodingKeys: String, CodingKey {
        case repository, jobs
        case githubConfigured = "github_configured"
        case dispatchAvailable = "dispatch_available"
    }
}

struct BuildLogsResponse: Codable, Sendable {
    let buildId: String
    let logs: String

    enum CodingKeys: String, CodingKey {
        case buildId = "build_id"
        case logs
    }
}

struct SweepResult: Codable, Sendable {
    let removedCount: Int
    let removedBytes: Int64?

    enum CodingKeys: String, CodingKey {
        case removedCount = "removed_count"
        case removedBytes = "removed_bytes"
    }
}
