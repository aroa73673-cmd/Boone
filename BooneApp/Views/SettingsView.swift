import SwiftUI

/// The Settings tab: build configuration and the system's limits,
/// shown in-app so they are visible to whoever uses the app.
struct SettingsView: View {
    @AppStorage("boone.buildUnsignedByDefault") private var buildUnsignedByDefault = true
    @AppStorage("boone.preferredExportMethod") private var preferredExportMethod = ExportMethod.adHoc.rawValue

    var body: some View {
        NavigationStack {
            Form {
                Section("Build") {
                    Toggle("Build unsigned IPA by default", isOn: $buildUnsignedByDefault)
                    Picker("Preferred export method", selection: $preferredExportMethod) {
                        ForEach(ExportMethod.allCases, id: \.self) { method in
                            Text(method.displayName).tag(method.rawValue)
                        }
                    }
                    Text("The unsigned IPA is the default: it is re-signed by you, on your iPhone, with your own signing. A signed IPA is only produced when the signing secrets are configured in the repository.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Section("Environment") {
                    LabeledContent("Xcode required", value: "26 or later")
                    LabeledContent("iOS SDK", value: "26 or later")
                    LabeledContent("Deployment target", value: "iOS 17.0")
                    LabeledContent("Runner", value: "macOS 26 (GitHub Actions)")
                }

                Section("Limitations") {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("• Closed-source App Store apps cannot be rebuilt 1:1 from an IPA — this system builds from source.")
                        Text("• An unsigned IPA does not install until you re-sign it.")
                        Text("• There is no interactive Simulator here; builds and unit tests run headlessly on the cloud Mac.")
                        Text("• Apple requires the iOS 27 SDK from April 2027 — the workflow pins Xcode 26 by major version so that bump is a one-line change.")
                    }
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                }

                Section("About") {
                    LabeledContent("App", value: "Boone")
                    LabeledContent("Version", value: "1.0.0 (1)")
                    Text("Boone is the reusable iOS build foundation: prepare source, build the IPA on a cloud Mac, sign it yourself.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Settings")
        }
    }
}

enum ExportMethod: String, CaseIterable {
    case development
    case adHoc = "ad-hoc"
    case appStoreConnect = "app-store-connect"

    var displayName: String {
        switch self {
        case .development: return "Development"
        case .adHoc: return "Ad Hoc"
        case .appStoreConnect: return "App Store Connect"
        }
    }
}

#Preview {
    SettingsView()
}
