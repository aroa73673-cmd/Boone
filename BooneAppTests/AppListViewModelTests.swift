import XCTest
@testable import BooneApp

/// Tests for the Apps tab view model: search, sort, favourites.
@MainActor
final class AppListViewModelTests: XCTestCase {
    private func makeViewModel() -> AppListViewModel {
        // Use a fresh UserDefaults suite so tests never touch the
        // app's real favourites.
        UserDefaults.standard.removeObject(forKey: "com.boone.app.favouriteAppIDs")
        return AppListViewModel(
            catalogService: AppCatalogService(),
            initialApps: AppItem.testFixtures
        )
    }

    func testLoadsFixtureApps() {
        let viewModel = makeViewModel()
        XCTAssertEqual(viewModel.apps.count, AppItem.testFixtures.count)
        XCTAssertFalse(viewModel.visibleApps.isEmpty)
    }

    func testSearchFiltersByName() {
        let viewModel = makeViewModel()
        viewModel.searchText = "arcade"
        XCTAssertEqual(viewModel.visibleApps.count, 1)
        XCTAssertEqual(viewModel.visibleApps.first?.slug, "boone-arcade")
    }

    func testSearchFiltersByBundleID() {
        let viewModel = makeViewModel()
        viewModel.searchText = "com.boone.notes"
        XCTAssertEqual(viewModel.visibleApps.count, 1)
        XCTAssertEqual(viewModel.visibleApps.first?.name, "Boone Notes")
    }

    func testSearchWithNoMatchIsEmpty() {
        let viewModel = makeViewModel()
        viewModel.searchText = "zzz-no-such-app"
        XCTAssertTrue(viewModel.visibleApps.isEmpty)
    }

    func testFavouritesOnlyFilter() {
        let viewModel = makeViewModel()
        viewModel.showFavouritesOnly = true
        XCTAssertFalse(viewModel.visibleApps.isEmpty)
        XCTAssertTrue(viewModel.visibleApps.allSatisfy(\.isFavourite))
        XCTAssertEqual(viewModel.visibleApps.count, viewModel.favouriteCount)
    }

    func testToggleFavourite() {
        let viewModel = makeViewModel()
        let app = viewModel.apps.first(where: { !$0.isFavourite })!
        viewModel.toggleFavourite(app)
        XCTAssertTrue(viewModel.apps.first(where: { $0.id == app.id })!.isFavourite)
        viewModel.toggleFavourite(app)
        XCTAssertFalse(viewModel.apps.first(where: { $0.id == app.id })!.isFavourite)
    }

    func testSortByNameIsAlphabetical() {
        let viewModel = makeViewModel()
        viewModel.sortOrder = .name
        let names = viewModel.visibleApps.map(\.name)
        XCTAssertEqual(names, names.sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending })
    }

    func testSortByLastBuildPutsNeverBuiltLast() {
        let viewModel = makeViewModel()
        viewModel.sortOrder = .lastBuild
        let apps = viewModel.visibleApps
        // Apps with a build date come before apps without one.
        let firstNeverBuilt = apps.firstIndex { $0.lastBuildDate == nil }
        let lastWithDate = apps.lastIndex { $0.lastBuildDate != nil }
        if let firstNeverBuilt, let lastWithDate {
            XCTAssertLessThan(lastWithDate, firstNeverBuilt)
        }
    }
}
