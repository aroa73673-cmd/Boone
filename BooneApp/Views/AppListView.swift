import SwiftUI

/// The Apps tab: searchable, sortable catalogue of apps.
struct AppListView: View {
    @EnvironmentObject private var viewModel: AppListViewModel

    var body: some View {
        NavigationStack {
            List {
                if viewModel.visibleApps.isEmpty {
                    ContentUnavailableView(
                        "No apps found",
                        systemImage: "magnifyingglass",
                        description: Text("Try a different search, or turn off the favourites filter.")
                    )
                } else {
                    ForEach(viewModel.visibleApps) { app in
                        NavigationLink(value: app) {
                            AppRow(app: app) {
                                viewModel.toggleFavourite(app)
                            }
                        }
                    }
                }
            }
            .navigationTitle("Apps")
            .searchable(text: $viewModel.searchText, prompt: "Search apps or bundle IDs")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker("Sort", selection: $viewModel.sortOrder) {
                            ForEach(AppListViewModel.SortOrder.allCases, id: \.self) { order in
                                Text(order.displayName).tag(order)
                            }
                        }
                        Toggle("Favourites only", isOn: $viewModel.showFavouritesOnly)
                    } label: {
                        Label("Sort and filter", systemImage: "line.3.horizontal.decrease.circle")
                    }
                }
            }
            .navigationDestination(for: AppItem.self) { app in
                AppDetailView(app: app)
            }
            .overlay {
                if viewModel.isLoading {
                    ProgressView("Loading catalog…")
                }
            }
            .refreshable {
                await viewModel.reload()
            }
            .task {
                if viewModel.apps.isEmpty {
                    await viewModel.reload()
                }
            }
            .safeAreaInset(edge: .bottom) {
                if let error = viewModel.errorMessage {
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(.red)
                        .padding()
                        .frame(maxWidth: .infinity)
                        .background(.ultraThinMaterial)
                }
            }
        }
    }
}

private struct AppRow: View {
    let app: AppItem
    let onToggleFavourite: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: app.category == .game ? "gamecontroller" : "app.badge")
                .font(.title2)
                .foregroundStyle(.tint)
                .frame(width: 36, height: 36)
                .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))

            VStack(alignment: .leading, spacing: 3) {
                Text(app.name)
                    .font(.headline)
                Text(app.shortDescription)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                Text(app.bundleID)
                    .font(.caption)
                    .foregroundStyle(.tertiary)
                    .textSelection(.enabled)
            }

            Spacer()

            VStack(alignment: .trailing, spacing: 4) {
                BuildStatusBadge(status: app.lastBuildStatus)
                Button(action: onToggleFavourite) {
                    Image(systemName: app.isFavourite ? "star.fill" : "star")
                        .foregroundStyle(app.isFavourite ? .yellow : .secondary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(app.isFavourite ? "Remove \(app.name) from favourites" : "Add \(app.name) to favourites")
            }
        }
        .padding(.vertical, 4)
    }
}

struct BuildStatusBadge: View {
    let status: BuildStatus

    var body: some View {
        Text(status.displayName)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(badgeColor.opacity(0.15), in: Capsule())
            .foregroundStyle(badgeColor)
    }

    private var badgeColor: Color {
        switch status {
        case .succeeded: return .green
        case .failed: return .red
        case .running, .queued: return .orange
        case .cancelled, .skipped: return .gray
        case .neverBuilt: return .secondary
        }
    }
}

#Preview {
    AppListView()
        .environmentObject(AppListViewModel(catalogService: AppCatalogService(), initialApps: AppItem.testFixtures))
}
