import Foundation

struct BuildArtifact: Identifiable, Codable, Equatable, Hashable, Sendable {
    var id: String { name }
    let name: String
    let sizeBytes: Int64
    let sha256: String
    let signed: Bool
    let verified: Bool
    let downloadPath: String

    enum CodingKeys: String, CodingKey {
        case name
        case sizeBytes = "size_bytes"
        case sha256
        case signed
        case verified
        case downloadPath = "download_path"
    }
}

struct BuildStep: Identifiable, Codable, Equatable, Hashable, Sendable {
    var id: String { name }
    let name: String
    let status: String?
    let conclusion: String?
    let runnerName: String?

    enum CodingKeys: String, CodingKey {
        case name
        case status
        case conclusion
        case runnerName = "runner_name"
    }
}

/// Real CI / macOS worker build job returned by the Boone backend.
struct BuildJob: Identifiable, Codable, Equatable, Hashable, Sendable {
    var id: String { buildId }
    let buildId: String
    var targetType: String
    var appSlug: String
    var appName: String
    var projectId: String?
    var bundleId: String
    var scheme: String
    var configuration: String
    var lane: String
    var buildUnsigned: Bool
    var buildSigned: Bool
    var exportMethod: String
    var backend: String
    var status: BuildStatus
    var createdAt: Date
    var startedAt: Date?
    var finishedAt: Date?
    var xcodeVersion: String
    var runner: String
    var githubRunId: Int?
    var runNumber: Int
    var githubRunURL: String?
    var failureReason: String?
    var artifacts: [BuildArtifact]
    var steps: [BuildStep]

    var isSigned: Bool { buildSigned && !buildUnsigned }

    enum CodingKeys: String, CodingKey {
        case buildId = "build_id"
        case targetType = "target_type"
        case appSlug = "app_slug"
        case appName = "app_name"
        case projectId = "project_id"
        case bundleId = "bundle_id"
        case scheme
        case configuration
        case lane
        case buildUnsigned = "build_unsigned"
        case buildSigned = "build_signed"
        case exportMethod = "export_method"
        case backend
        case status
        case createdAt = "created_at"
        case startedAt = "started_at"
        case finishedAt = "finished_at"
        case xcodeVersion = "xcode_version"
        case runner
        case githubRunId = "github_run_id"
        case runNumber = "github_run_number"
        case githubRunURL = "github_run_url"
        case failureReason = "failure_reason"
        case artifacts
        case steps
    }

    init(
        buildId: String = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(),
        targetType: String = "registry",
        appSlug: String,
        appName: String,
        projectId: String? = nil,
        bundleId: String = "",
        scheme: String = "",
        configuration: String = "Release",
        lane: String = "build",
        buildUnsigned: Bool = true,
        buildSigned: Bool = false,
        exportMethod: String = "ad-hoc",
        backend: String = "github_actions",
        status: BuildStatus,
        createdAt: Date = Date(),
        startedAt: Date? = nil,
        finishedAt: Date? = nil,
        xcodeVersion: String = "26",
        runner: String = "macos-26",
        githubRunId: Int? = nil,
        runNumber: Int = 0,
        githubRunURL: String? = nil,
        failureReason: String? = nil,
        artifacts: [BuildArtifact] = [],
        steps: [BuildStep] = []
    ) {
        self.buildId = buildId
        self.targetType = targetType
        self.appSlug = appSlug
        self.appName = appName
        self.projectId = projectId
        self.bundleId = bundleId
        self.scheme = scheme
        self.configuration = configuration
        self.lane = lane
        self.buildUnsigned = buildUnsigned
        self.buildSigned = buildSigned
        self.exportMethod = exportMethod
        self.backend = backend
        self.status = status
        self.createdAt = createdAt
        self.startedAt = startedAt
        self.finishedAt = finishedAt
        self.xcodeVersion = xcodeVersion
        self.runner = runner
        self.githubRunId = githubRunId
        self.runNumber = runNumber
        self.githubRunURL = githubRunURL
        self.failureReason = failureReason
        self.artifacts = artifacts
        self.steps = steps
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        buildId = try c.decode(String.self, forKey: .buildId)
        targetType = try c.decodeIfPresent(String.self, forKey: .targetType) ?? "registry"
        appSlug = try c.decodeIfPresent(String.self, forKey: .appSlug) ?? ""
        appName = try c.decodeIfPresent(String.self, forKey: .appName) ?? "App"
        projectId = try c.decodeIfPresent(String.self, forKey: .projectId)
        bundleId = try c.decodeIfPresent(String.self, forKey: .bundleId) ?? ""
        scheme = try c.decodeIfPresent(String.self, forKey: .scheme) ?? ""
        configuration = try c.decodeIfPresent(String.self, forKey: .configuration) ?? "Release"
        lane = try c.decodeIfPresent(String.self, forKey: .lane) ?? "build"
        buildUnsigned = try c.decodeIfPresent(Bool.self, forKey: .buildUnsigned) ?? true
        buildSigned = try c.decodeIfPresent(Bool.self, forKey: .buildSigned) ?? false
        exportMethod = try c.decodeIfPresent(String.self, forKey: .exportMethod) ?? "ad-hoc"
        backend = try c.decodeIfPresent(String.self, forKey: .backend) ?? "github_actions"
        status = try c.decodeIfPresent(BuildStatus.self, forKey: .status) ?? .queued
        createdAt = try c.decodeIfPresent(Date.self, forKey: .createdAt) ?? Date()
        startedAt = try c.decodeIfPresent(Date.self, forKey: .startedAt)
        finishedAt = try c.decodeIfPresent(Date.self, forKey: .finishedAt)
        xcodeVersion = try c.decodeIfPresent(String.self, forKey: .xcodeVersion) ?? "26"
        runner = try c.decodeIfPresent(String.self, forKey: .runner) ?? "macos-26"
        githubRunId = try c.decodeIfPresent(Int.self, forKey: .githubRunId)
        runNumber = try c.decodeIfPresent(Int.self, forKey: .runNumber) ?? 0
        githubRunURL = try c.decodeIfPresent(String.self, forKey: .githubRunURL)
        failureReason = try c.decodeIfPresent(String.self, forKey: .failureReason)
        artifacts = try c.decodeIfPresent([BuildArtifact].self, forKey: .artifacts) ?? []
        steps = try c.decodeIfPresent([BuildStep].self, forKey: .steps) ?? []
    }

    /// Required because `init(from:)` is handwritten. Swift does not synthesize `encode(to:)` in that case.
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(buildId, forKey: .buildId)
        try c.encode(targetType, forKey: .targetType)
        try c.encode(appSlug, forKey: .appSlug)
        try c.encode(appName, forKey: .appName)
        try c.encodeIfPresent(projectId, forKey: .projectId)
        try c.encode(bundleId, forKey: .bundleId)
        try c.encode(scheme, forKey: .scheme)
        try c.encode(configuration, forKey: .configuration)
        try c.encode(lane, forKey: .lane)
        try c.encode(buildUnsigned, forKey: .buildUnsigned)
        try c.encode(buildSigned, forKey: .buildSigned)
        try c.encode(exportMethod, forKey: .exportMethod)
        try c.encode(backend, forKey: .backend)
        try c.encode(status, forKey: .status)
        try c.encode(createdAt, forKey: .createdAt)
        try c.encodeIfPresent(startedAt, forKey: .startedAt)
        try c.encodeIfPresent(finishedAt, forKey: .finishedAt)
        try c.encode(xcodeVersion, forKey: .xcodeVersion)
        try c.encode(runner, forKey: .runner)
        try c.encodeIfPresent(githubRunId, forKey: .githubRunId)
        try c.encode(runNumber, forKey: .runNumber)
        try c.encodeIfPresent(githubRunURL, forKey: .githubRunURL)
        try c.encodeIfPresent(failureReason, forKey: .failureReason)
        try c.encode(artifacts, forKey: .artifacts)
        try c.encode(steps, forKey: .steps)
    }

    var duration: TimeInterval? {
        guard let finishedAt else { return nil }
        let start = startedAt ?? createdAt
        return max(0, finishedAt.timeIntervalSince(start))
    }

    var durationText: String {
        guard let duration else { return "—" }
        let minutes = Int(duration) / 60
        let seconds = Int(duration) % 60
        if minutes > 0 {
            return "\(minutes)m \(seconds)s"
        }
        return "\(seconds)s"
    }
}
