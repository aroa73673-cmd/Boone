import Foundation

/// One app known to the Boone build system.
///
/// The catalogue is the source of truth for "which apps can this system
/// build". It mirrors `apps/registry.json` in the repository: every
/// registered app should appear here, and every item here should be
/// registered there.
struct AppItem: Identifiable, Codable, Equatable, Hashable {
    let id: UUID
    var slug: String
    var name: String
    var bundleID: String
    var shortDescription: String
    var category: Category
    var isFavourite: Bool
    var lastBuildStatus: BuildStatus
    var lastBuildDate: Date?

    enum Category: String, Codable, CaseIterable {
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
        category: Category,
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
        self.isFavourite = isFavourite
        self.lastBuildStatus = lastBuildStatus
        self.lastBuildDate = lastBuildDate
    }

    /// Apps a new user sees before any real app is registered.
    static let samples: [AppItem] = [
        AppItem(
            slug: "boone",
            name: "Boone",
            bundleID: "com.boone.app",
            shortDescription: "The reference app for this build system — catalogue, builds and settings in one place.",
            category: .reference,
            isFavourite: true,
            lastBuildStatus: .succeeded,
            lastBuildDate: Date(timeIntervalSinceNow: -3_600)
        ),
        AppItem(
            slug: "boone-notes",
            name: "Boone Notes",
            bundleID: "com.boone.notes",
            shortDescription: "Example second app: a plain-notes app that shows how a new app joins the system.",
            category: .productivity,
            lastBuildStatus: .neverBuilt
        ),
        AppItem(
            slug: "boone-arcade",
            name: "Boone Arcade",
            bundleID: "com.boone.arcade",
            shortDescription: "Example game app: a tiny arcade game used to prove the pipeline works for games too.",
            category: .game,
            lastBuildStatus: .queued
        ),
    ]
}
