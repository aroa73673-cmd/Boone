import Foundation

/// Status of a build job, as reported by the Boone backend / macOS worker.
enum BuildStatus: String, Codable, CaseIterable, Sendable {
    case neverBuilt
    case queued
    case running
    case succeeded
    case failed
    case cancelled
    case skipped

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = try container.decode(String.self)
        switch raw.lowercased() {
        case "neverbuilt", "never_built": self = .neverBuilt
        case "queued", "waiting", "pending", "requested": self = .queued
        case "running", "in_progress": self = .running
        case "succeeded", "success": self = .succeeded
        case "failed", "failure", "timed_out": self = .failed
        case "cancelled", "canceled": self = .cancelled
        case "skipped": self = .skipped
        default: self = .failed
        }
    }

    /// A handwritten `init(from:)` suppresses synthesized `encode(to:)`.
    /// Write the raw name so the alias decoder and JSON round-trips stay aligned.
    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }

    var displayName: String {
        switch self {
        case .neverBuilt: return "Never built"
        case .queued: return "Queued"
        case .running: return "Running"
        case .succeeded: return "Succeeded"
        case .failed: return "Failed"
        case .cancelled: return "Cancelled"
        case .skipped: return "Skipped"
        }
    }

    /// True when the job is finished, successfully or not.
    var isTerminal: Bool {
        switch self {
        case .succeeded, .failed, .cancelled, .skipped, .neverBuilt: return true
        case .queued, .running: return false
        }
    }
}

/// One app known to the Boone build system (from `apps/registry.json` via `/api/catalog`).
struct AppItem: Identifiable, Codable, Equatable, Hashable, Sendable {
    let id: UUID
    var slug: String
    var name: String
    var bundleID: String
    var shortDescription: String
    var category: Category
    var status: String
    var buildType: String
    var scheme: String
    var runner: String
    var sourceMode: String
    var isFavourite: Bool
    var lastBuildStatus: BuildStatus
    var lastBuildDate: Date?

    enum Category: String, Codable, CaseIterable, Sendable {
        case utility
        case game
        case productivity
        case reference

        var displayName: String {
            switch self {
            case .utility: return "Utility"
            case .game: return "Game"
            case .productivity: return "Productivity"
            case .reference: return "Reference"
            }
        }
    }

    init(
        id: UUID = UUID(),
        slug: String,
        name: String,
        bundleID: String,
        shortDescription: String,
        category: Category = .utility,
        status: String = "active",
        buildType: String = "xcode",
        scheme: String = "",
        runner: String = "macos-26",
        sourceMode: String = "local",
        isFavourite: Bool = false,
        lastBuildStatus: BuildStatus = .neverBuilt,
        lastBuildDate: Date? = nil
    ) {
        self.id = id
        self.slug = slug
        self.name = name
        self.bundleID = bundleID
        self.shortDescription = shortDescription
        self.category = category
        self.status = status
        self.buildType = buildType
        self.scheme = scheme
        self.runner = runner
        self.sourceMode = sourceMode
        self.isFavourite = isFavourite
        self.lastBuildStatus = lastBuildStatus
        self.lastBuildDate = lastBuildDate
    }

    /// Stable deterministic UUID from slug so favourites persist across backend reloads.
    static func stableID(for slug: String) -> UUID {
        var bytes = [UInt8](repeating: 0, count: 16)
        let utf8 = Array(slug.utf8)
        for (i, b) in utf8.enumerated() {
            bytes[i % 16] ^= b &+ UInt8(i & 0xFF)
        }
        bytes[6] = (bytes[6] & 0x0F) | 0x40
        bytes[8] = (bytes[8] & 0x3F) | 0x80
        return UUID(uuid: (
            bytes[0], bytes[1], bytes[2], bytes[3],
            bytes[4], bytes[5], bytes[6], bytes[7],
            bytes[8], bytes[9], bytes[10], bytes[11],
            bytes[12], bytes[13], bytes[14], bytes[15]
        ))
    }

    /// Test & SwiftUI Preview fixtures only — never used by production services.
    static let testFixtures: [AppItem] = [
        AppItem(
            id: stableID(for: "boone"),
            slug: "boone",
            name: "Boone",
            bundleID: "com.boone.app",
            shortDescription: "The reference app for this build system.",
            category: .reference,
            isFavourite: true,
            lastBuildStatus: .succeeded,
            lastBuildDate: Date(timeIntervalSinceNow: -3_600)
        ),
        AppItem(
            id: stableID(for: "boone-notes"),
            slug: "boone-notes",
            name: "Boone Notes",
            bundleID: "com.boone.notes",
            shortDescription: "Notes fixture for unit tests.",
            category: .productivity,
            lastBuildStatus: .neverBuilt
        ),
        AppItem(
            id: stableID(for: "boone-arcade"),
            slug: "boone-arcade",
            name: "Boone Arcade",
            bundleID: "com.boone.arcade",
            shortDescription: "Game fixture for unit tests.",
            category: .game,
            lastBuildStatus: .queued
        ),
    ]
}
