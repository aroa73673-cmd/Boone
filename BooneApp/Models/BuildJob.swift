import Foundation

/// Status of a single build job, as reported by the CI pipeline.
enum BuildStatus: String, Codable, CaseIterable {
    case neverBuilt
    case queued
    case running
    case succeeded
    case failed
    case skipped

    var displayName: String {
        switch self {
        case .neverBuilt: return "Never built"
        case .queued: return "Queued"
        case .running: return "Running"
        case .succeeded: return "Succeeded"
        case .failed: return "Failed"
        case .skipped: return "Skipped"
        }
    }

    /// True when the job is finished, successfully or not.
    var isTerminal: Bool {
        switch self {
        case .succeeded, .failed, .skipped, .neverBuilt: return true
        case .queued, .running: return false
        }
    }
}

/// One CI build of one app.
struct BuildJob: Identifiable, Codable, Equatable, Hashable {
    let id: UUID
    var appSlug: String
    var appName: String
    var status: BuildStatus
    var startedAt: Date
    var finishedAt: Date?
    var runNumber: Int
    var isSigned: Bool
    var xcodeVersion: String
    var failureReason: String?

    init(
        id: UUID = UUID(),
        appSlug: String,
        appName: String,
        status: BuildStatus,
        startedAt: Date,
        finishedAt: Date? = nil,
        runNumber: Int,
        isSigned: Bool = false,
        xcodeVersion: String = "26.0",
        failureReason: String? = nil
    ) {
        self.id = id
        self.appSlug = appSlug
        self.appName = appName
        self.status = status
        self.startedAt = startedAt
        self.finishedAt = finishedAt
        self.runNumber = runNumber
        self.isSigned = isSigned
        self.xcodeVersion = xcodeVersion
        self.failureReason = failureReason
    }

    /// Duration in seconds, when the job finished. Nil while running.
    var duration: TimeInterval? {
        guard let finishedAt else { return nil }
        return finishedAt.timeIntervalSince(startedAt)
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

    static let samples: [BuildJob] = [
        BuildJob(
            appSlug: "boone",
            appName: "Boone",
            status: .succeeded,
            startedAt: Date(timeIntervalSinceNow: -7_200),
            finishedAt: Date(timeIntervalSinceNow: -6_840),
            runNumber: 12,
            isSigned: false,
            xcodeVersion: "26.6"
        ),
        BuildJob(
            appSlug: "boone",
            appName: "Boone",
            status: .failed,
            startedAt: Date(timeIntervalSinceNow: -86_400),
            finishedAt: Date(timeIntervalSinceNow: -86_100),
            runNumber: 11,
            isSigned: false,
            xcodeVersion: "26.6",
            failureReason: "Signing secrets missing — signed job skipped, unsigned archive failed on a test."
        ),
        BuildJob(
            appSlug: "boone-arcade",
            appName: "Boone Arcade",
            status: .queued,
            startedAt: Date(timeIntervalSinceNow: -300),
            runNumber: 3,
            isSigned: false,
            xcodeVersion: "26.6"
        ),
    ]
}
