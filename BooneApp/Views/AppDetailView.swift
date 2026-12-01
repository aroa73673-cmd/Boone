import SwiftUI

/// Detail screen for one registered app with a real backend build action.
struct AppDetailView: View {
    @EnvironmentObject private var buildsVM: BuildsViewModel
    let app: AppItem
    @State private var requestSigned = false

    var body: some View {
        List {
            Section("App") {
                LabeledContent("Name", value: app.name)
                LabeledContent("Bundle ID", value: app.bundleID)
                LabeledContent("Category", value: app.category.displayName)
                LabeledContent("Slug", value: app.slug)
                LabeledContent("Status", value: app.status)
                LabeledContent("Scheme", value: app.scheme.isEmpty ? "—" : app.scheme)
                LabeledContent("Source", value: app.sourceMode)
                LabeledContent("Runner", value: app.runner)
            }

            Section("Description") {
                Text(app.shortDescription)
            }

            Section("Last known local status") {
                LabeledContent("Status", value: app.lastBuildStatus.displayName)
                if let date = app.lastBuildDate {
                    LabeledContent("Date", value: date.formatted(date: .abbreviated, time: .shortened))
                } else {
                    Text("Open Builds for live job history from the Boone backend.")
                        .foregroundStyle(.secondary)
                }
            }

            Section("Build") {
                Toggle("Request signed IPA", isOn: $requestSigned)
                Button {
                    Task {
                        _ = await buildsVM.startRegistryBuild(
                            appSlug: app.slug,
                            signed: requestSigned
                        )
                    }
                } label: {
                    if buildsVM.isStartingBuild {
                        ProgressView()
                    } else {
                        Label("Start Real Build", systemImage: "hammer.fill")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(buildsVM.isStartingBuild || app.status != "active")

                if let error = buildsVM.errorMessage {
                    Text(error).font(.caption).foregroundStyle(.red)
                }
                Text("This starts a real backend job (GitHub Actions macOS runner or claimed Mac worker). Success requires a verified IPA artifact.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("How this app is built") {
                Text("Registered apps are built from their source configuration on a macOS/Xcode worker. The unsigned IPA is the default; a signed IPA is produced only when Apple signing secrets are configured.")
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
        AppDetailView(app: AppItem.testFixtures[0])
            .environmentObject(BuildsViewModel(buildService: BuildService()))
    }
}
