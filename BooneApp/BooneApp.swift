import SwiftUI

/// Boone — mobile-controlled iOS development, inspection, modification, and Xcode build platform.
@main
struct BooneApp: App {
    @StateObject private var appListViewModel = AppListViewModel(
        catalogService: AppCatalogService()
    )
    @StateObject private var buildsViewModel = BuildsViewModel(
        buildService: BuildService()
    )
    @StateObject private var uploadViewModel = UploadViewModel()
    @StateObject private var workspaceViewModel = WorkspaceViewModel()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(appListViewModel)
                .environmentObject(buildsViewModel)
                .environmentObject(uploadViewModel)
                .environmentObject(workspaceViewModel)
                .onChange(of: scenePhase) { _, phase in
                    if phase != .active {
                        uploadViewModel.prepareForBackground()
                    }
                }
        }
    }

    @Environment(\.scenePhase) private var scenePhase
}
