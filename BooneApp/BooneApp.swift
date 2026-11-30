import SwiftUI

/// Boone — the reference app for the Boone iOS build foundation.
///
/// The app itself is a small catalogue: it lists the apps this build
/// system knows about, shows their build jobs, and documents the
/// system's own settings and limitations in-app. It exists to prove
/// the pipeline end-to-end and to be copied when a new app is added.
@main
struct BooneApp: App {
    @StateObject private var appListViewModel = AppListViewModel(
        catalogService: AppCatalogService()
    )
    @StateObject private var buildsViewModel = BuildsViewModel(
        buildService: BuildService()
    )

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(appListViewModel)
                .environmentObject(buildsViewModel)
        }
    }
}
