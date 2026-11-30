import Foundation

/// State for the Builds tab.
@MainActor
final class BuildsViewModel: ObservableObject {
    @Published private(set) var jobs: [BuildJob] = []
    @Published private(set) var isRefreshing: Bool = false
    @Published var selectedStatus: BuildStatus?

    private let buildService: BuildService

    init(buildService: BuildService) {
        self.buildService = buildService
        self.jobs = buildService.loadJobs()
    }

    var visibleJobs: [BuildJob] {
        guard let selectedStatus else { return jobs }
        return jobs.filter { $0.status == selectedStatus }
    }

    var latestJob: BuildJob? { jobs.first }

    var succeededCount: Int { jobs.filter { $0.status == .succeeded }.count }
    var failedCount: Int { jobs.filter { $0.status == .failed }.count }

    func refresh() {
        isRefreshing = true
        jobs = buildService.refreshedJobs(from: jobs)
        isRefreshing = false
    }

    func reload() {
        jobs = buildService.loadJobs()
    }
}
