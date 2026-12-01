import Foundation

/// Loads the real catalogue of registered apps from `/api/catalog` and
/// persists favourites locally in `UserDefaults`.
final class AppCatalogService: Sendable {
    private let api: BooneAPIClient
    private let favouritesKey = "com.boone.app.favouriteAppIDs"

    init(api: BooneAPIClient = BooneAPIClient()) {
        self.api = api
    }

    func fetchApps() async throws -> [AppItem] {
        let catalog = try await api.request(CatalogResponse.self, path: "/api/catalog")
        let favourites = favouriteIDs() ?? []
        return catalog.apps.map { entry in
            let id = AppItem.stableID(for: entry.slug)
            let category: AppItem.Category = entry.slug.contains("game") || entry.slug.contains("arcade")
                ? .game
                : (entry.slug == "boone" ? .reference : .utility)
            return AppItem(
                id: id,
                slug: entry.slug,
                name: entry.name,
                bundleID: entry.bundleId,
                shortDescription: "\(entry.buildType.uppercased()) · \(entry.sourceMode) source · scheme \(entry.scheme)",
                category: category,
                status: entry.status,
                buildType: entry.buildType,
                scheme: entry.scheme,
                runner: entry.runner,
                sourceMode: entry.sourceMode,
                isFavourite: favourites.contains(id),
                lastBuildStatus: .neverBuilt,
                lastBuildDate: nil
            )
        }
    }

    func applyFavourites(to items: [AppItem]) -> [AppItem] {
        // When nothing has been stored yet, keep each item's own default so
        // fixtures and previews retain their favourite state.
        guard let favourites = favouriteIDs() else { return items }
        return items.map { item in
            var copy = item
            copy.isFavourite = favourites.contains(item.id)
            return copy
        }
    }

    func setFavourite(_ app: AppItem, isFavourite: Bool) {
        var ids = favouriteIDs() ?? []
        if isFavourite {
            ids.insert(app.id)
        } else {
            ids.remove(app.id)
        }
        saveFavouriteIDs(ids)
    }

    private func favouriteIDs() -> Set<UUID>? {
        guard let stored = UserDefaults.standard.array(forKey: favouritesKey) as? [String] else {
            return nil
        }
        return Set(stored.compactMap(UUID.init(uuidString:)))
    }

    private func saveFavouriteIDs(_ ids: Set<UUID>) {
        UserDefaults.standard.set(ids.map(\.uuidString), forKey: favouritesKey)
    }
}
