import SwiftUI

/// Root view: three tabs — Apps, Builds, Settings.
struct ContentView: View {
    var body: some View {
        TabView {
            AppListView()
                .tabItem {
                    Label("Apps", systemImage: "square.grid.2x2")
                }

            BuildsView()
                .tabItem {
                    Label("Builds", systemImage: "hammer")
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
        .environmentObject(AppListViewModel(catalogService: AppCatalogService()))
        .environmentObject(BuildsViewModel(buildService: BuildService()))
}
