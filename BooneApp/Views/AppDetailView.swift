import SwiftUI

/// Detail screen for one app: identity, last build, and what the
/// build system can and cannot do with it.
struct AppDetailView: View {
    let app: AppItem

    var body: some View {
        List {
            Section("App") {
                LabeledContent("Name", value: app.name)
                LabeledContent("Bundle ID", value: app.bundleID)
                LabeledContent("Category", value: app.category.displayName)
                LabeledContent("Slug", value: app.slug)
            }

            Section("Description") {
                Text(app.shortDescription)
            }

            Section("Last build") {
                LabeledContent("Status", value: app.lastBuildStatus.displayName)
                if let date = app.lastBuildDate {
                    LabeledContent("Date", value: date.formatted(date: .abbreviated, time: .shortened))
                } else {
                    Text("This app has never been built by the system yet.")
                        .foregroundStyle(.secondary)
                }
            }

            Section("How this app is built") {
                Text("This app is built from its source code on a GitHub Actions macOS runner (Xcode 26, iOS 26 SDK). The unsigned IPA is exported by default; a signed IPA is produced only when the signing secrets are configured in the repository.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle(app.name)
        .navigationBarTitleDisplayMode(.inline)
    }
}

#Preview {
    NavigationStack {
        AppDetailView(app: AppItem.samples[0])
    }
}
