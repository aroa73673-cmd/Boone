import SwiftUI

/// Root view: five mobile-first tabs for Dashboard, Apps, Workspace, Builds, and Settings.
struct ContentView: View {
    var body: some View {
        TabView {
            DashboardView()
                .tabItem {
                    Label("Dashboard", systemImage: "gauge.with.dots.needle.bottom.50percent")
                }

            AppListView()
                .tabItem {
                    Label("Apps", systemImage: "square.grid.2x2")
                }

            WorkspaceView()
                .tabItem {
                    Label("Workspace", systemImage: "folder.badge.gearshape")
                }

            BuildsView()
                .tabItem {
                    Label("Builds", systemImage: "hammer")
                }

            BallPredictorView()
                .tabItem {
                    Label("Ball", systemImage: "figure.basketball")
                }

            SettingsView()
                .tabItem {
                    Label("Settings", systemImage: "gear")
                }
        }
    }
}

#Preview {
    ContentView()
        .environmentObject(
            AppListViewModel(
                catalogService: AppCatalogService(),
                initialApps: AppItem.testFixtures
            )
        )
        .environmentObject(BuildsViewModel(buildService: BuildService()))
        .environmentObject(UploadViewModel())
        .environmentObject(WorkspaceViewModel())
}

