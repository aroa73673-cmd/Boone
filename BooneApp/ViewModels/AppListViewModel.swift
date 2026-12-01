import Foundation

/// State for the Apps / Library tab: real backend catalog, search, sort, favourites.
@MainActor
final class AppListViewModel: ObservableObject {
    enum SortOrder: String, CaseIterable {
        case name
        case category
        case lastBuild

        var displayName: String {
            switch self {
            case .name: return "Name"
            case .category: return "Category"
            case .lastBuild: return "Last build"
            }
        }
    }

    @Published private(set) var apps: [AppItem] = []
    @Published private(set) var isLoading: Bool = false
    @Published var errorMessage: String?
    @Published var searchText: String = ""
    @Published var sortOrder: SortOrder = .name
    @Published var showFavouritesOnly: Bool = false
    @Published var selectedApp: AppItem?

    private let catalogService: AppCatalogService

    init(catalogService: AppCatalogService, initialApps: [AppItem] = []) {
        self.catalogService = catalogService
        self.apps = catalogService.applyFavourites(to: initialApps)
    }

    var visibleApps: [AppItem] {
        var result = apps

        if showFavouritesOnly {
            result = result.filter(\.isFavourite)
        }

        let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !query.isEmpty {
            result = result.filter {
                $0.name.localizedCaseInsensitiveContains(query)
                    || $0.bundleID.localizedCaseInsensitiveContains(query)
                    || $0.shortDescription.localizedCaseInsensitiveContains(query)
                    || $0.slug.localizedCaseInsensitiveContains(query)
            }
        }

        switch sortOrder {
        case .name:
            result.sort { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
        case .category:
            result.sort {
                if $0.category.rawValue == $1.category.rawValue {
                    return $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
                }
                return $0.category.rawValue < $1.category.rawValue
            }
        case .lastBuild:
            result.sort {
                switch ($0.lastBuildDate, $1.lastBuildDate) {
                case (nil, nil): return $0.name < $1.name
                case (nil, _): return false
                case (_, nil): return true
                case let (a?, b?): return a > b
                }
            }
        }

        return result
    }

    var favouriteCount: Int { apps.filter(\.isFavourite).count }

    func toggleFavourite(_ app: AppItem) {
        guard let index = apps.firstIndex(where: { $0.id == app.id }) else { return }
        apps[index].isFavourite.toggle()
        catalogService.setFavourite(apps[index], isFavourite: apps[index].isFavourite)
    }

    func reload() async {
        isLoading = true
        errorMessage = nil
        do {
            apps = try await catalogService.fetchApps()
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
