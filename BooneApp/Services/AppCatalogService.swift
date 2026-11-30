import Foundation

/// Loads the catalogue of apps this build system knows about.
///
/// Today the catalogue is the sample set in `AppItem.samples` — the
/// reference app ships with it so the UI is useful on first launch.
/// The seam is deliberate: replace `loadApps()` with a loader that
/// reads `apps/registry.json` (bundled, or fetched from the repo) and
/// nothing else in the app changes. Favourites are persisted locally
/// in `UserDefaults` so they survive restarts.
final class AppCatalogService {
    private let favouritesKey = "com.boone.app.favouriteAppIDs"

    /// All apps, with persisted favourites applied.
    ///
    /// On the very first launch there is no stored set, so the samples'
    /// own favourites are used and immediately persisted — after that,
    /// the stored set is the truth, including an empty set (the user
    /// removed every favourite).
    func loadApps() -> [AppItem] {
        if UserDefaults.standard.object(forKey: favouritesKey) == nil {
            let defaults = Set(AppItem.samples.filter(\.isFavourite).map(\.id))
            saveFavouriteIDs(defaults)
            return AppItem.samples
        }
        let favourites = favouriteIDs()
        return AppItem.samples.map { app in
            var app = app
            app.isFavourite = favourites.contains(app.id)
            return app
        }
    }

    func setFavourite(_ app: AppItem, isFavourite: Bool) {
        var ids = favouriteIDs()
        if isFavourite {
            ids.insert(app.id)
        } else {
            ids.remove(app.id)
        }
        saveFavouriteIDs(ids)
    }

    // MARK: - Persistence (private)

    private func favouriteIDs() -> Set<UUID> {
        guard let stored = UserDefaults.standard.array(forKey: favouritesKey) as? [String] else {
            return []
        }
        return Set(stored.compactMap(UUID.init(uuidString:)))
    }

    private func saveFavouriteIDs(_ ids: Set<UUID>) {
        UserDefaults.standard.set(ids.map(\.uuidString), forKey: favouritesKey)
    }
}
