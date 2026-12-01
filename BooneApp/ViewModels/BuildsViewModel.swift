import Foundation

/// State for the Builds tab: real backend jobs, logs, cancellation, and artifact downloads.
@MainActor
final class BuildsViewModel: ObservableObject {
    @Published private(set) var jobs: [BuildJob] = []
    @Published private(set) var githubConfigured: Bool = false
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var isStartingBuild: Bool = false
    @Published var selectedStatus: BuildStatus?
    @Published var errorMessage: String?

    @Published var activeLogs: [String: String] = [:]
    @Published var activeDiagnosis: [String: BuildLogDiagnosis] = [:]
    @Published var downloadedArtifactURLs: [String: URL] = [:]
    @Published var downloadingArtifactKey: String?

    private let buildService: BuildService

    init(buildService: BuildService) {
        self.buildService = buildService
    }

    var visibleJobs: [BuildJob] {
        guard let selectedStatus else { return jobs }
        return jobs.filter { $0.status == selectedStatus }
    }

    var latestJob: BuildJob? { jobs.first }

    var succeededCount: Int { jobs.filter { $0.status == .succeeded }.count }
    var failedCount: Int { jobs.filter { $0.status == .failed }.count }
    var runningCount: Int { jobs.filter { !$0.status.isTerminal }.count }

    func refresh() async {
        isRefreshing = true
        errorMessage = nil
        do {
            let response = try await buildService.fetchBuilds()
            githubConfigured = response.githubConfigured
            jobs = response.jobs
        } catch {
            errorMessage = error.localizedDescription
        }
        isRefreshing = false
    }

    func refreshJob(_ buildId: String) async {
        errorMessage = nil
        do {
            let updated = try await buildService.refreshBuild(buildId: buildId)
            upsert(updated)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func startRegistryBuild(
        appSlug: String,
        lane: String = "build",
        signed: Bool = false,
        exportMethod: String = "ad-hoc"
    ) async -> BuildJob? {
        await startBuild(
            StartBuildRequest(
                targetType: "registry",
                appSlug: appSlug,
                projectId: nil,
                lane: lane,
                scheme: nil,
                configuration: "Release",
                buildUnsigned: !signed,
                buildSigned: signed,
                exportMethod: exportMethod,
                backend: "github_actions"
            )
        )
    }

    func startWorkspaceBuild(
        projectId: String,
        scheme: String?,
        configuration: String = "Release",
        signed: Bool = false,
        exportMethod: String = "ad-hoc",
        backend: String = "github_actions"
    ) async -> BuildJob? {
        await startBuild(
            StartBuildRequest(
                targetType: "workspace",
                appSlug: nil,
                projectId: projectId,
                lane: "build",
                scheme: scheme,
                configuration: configuration,
                buildUnsigned: !signed,
                buildSigned: signed,
                exportMethod: exportMethod,
                backend: backend
            )
        )
    }

    private func startBuild(_ request: StartBuildRequest) async -> BuildJob? {
        isStartingBuild = true
        errorMessage = nil
        defer { isStartingBuild = false }
        do {
            let job = try await buildService.startBuild(request)
            upsert(job)
            return job
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    func loadLogs(for buildId: String) async {
        do {
            let logs = try await buildService.fetchLogs(buildId: buildId)
            activeLogs[buildId] = logs
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func cancelBuild(_ buildId: String) async {
        do {
            let cancelled = try await buildService.cancelBuild(buildId: buildId)
            upsert(cancelled)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func diagnoseBuild(_ buildId: String, projectId: String? = nil) async {
        do {
            let diag = try await buildService.diagnoseBuild(buildId: buildId, projectId: projectId)
            activeDiagnosis[buildId] = diag
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func downloadArtifact(buildId: String, artifact: BuildArtifact) async {
        let key = "\(buildId):\(artifact.name)"
        downloadingArtifactKey = key
        errorMessage = nil
        do {
            let localURL = try await buildService.downloadArtifact(buildId: buildId, artifact: artifact)
            downloadedArtifactURLs[key] = localURL
        } catch {
            errorMessage = error.localizedDescription
        }
        downloadingArtifactKey = nil
    }

    private func upsert(_ job: BuildJob) {
        if let idx = jobs.firstIndex(where: { $0.buildId == job.buildId }) {
            jobs[idx] = job
        } else {
            jobs.insert(job, at: 0)
        }
    }
}
