import Foundation

/// Provides build jobs for the Builds tab.
///
/// This is the seam where a real GitHub Actions integration would go:
/// `loadJobs()` would call the GitHub API for workflow runs of
/// `.github/workflows/ios-build.yml` and map them to `BuildJob`.
/// Until that integration exists, the service returns the sample jobs
/// and a simulated refresh that marks queued jobs as running — the UI
/// and view model are written against this interface, not against the
/// sample data.
final class BuildService {
    func loadJobs() -> [BuildJob] {
        BuildJob.samples.sorted { $0.startedAt > $1.startedAt }
    }

    /// Simulates a refresh: queued jobs move to running. A real
    /// implementation would re-fetch from the GitHub API here.
    func refreshedJobs(from jobs: [BuildJob]) -> [BuildJob] {
        jobs.map { job in
            guard job.status == .queued else { return job }
            var job = job
            job.status = .running
            return job
        }
    }
}
