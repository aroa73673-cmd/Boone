import SwiftUI

/// Settings: backend connection, build defaults, and honest platform limits.
struct SettingsView: View {
    @AppStorage("boone.buildUnsignedByDefault") private var buildUnsignedByDefault = true
    @AppStorage("boone.preferredExportMethod") private var preferredExportMethod = ExportMethod.adHoc.rawValue

    @State private var serverURL = BooneConfiguration.shared.serverURLString
    @State private var controlToken = BooneConfiguration.shared.controlToken
    @State private var connectionMessage: String?
    @State private var isTesting = false
    @State private var serverSettings: ServerSettings?
    @State private var signing: SigningStatus?

    private let workspace = WorkspaceService()

    var body: some View {
        NavigationStack {
            Form {
                Section("Boone Backend") {
                    TextField("Server URL", text: $serverURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField("Control token", text: $controlToken)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Button("Save Connection") {
                        BooneConfiguration.shared.serverURLString = serverURL
                        BooneConfiguration.shared.controlToken = controlToken
                        connectionMessage = "Saved. Token is stored in the iOS Keychain."
                    }
                    Button {
                        Task { await testConnection() }
                    } label: {
                        if isTesting {
                            ProgressView()
                        } else {
                            Text("Test Connection")
                        }
                    }
                    if let connectionMessage {
                        Text(connectionMessage)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Text("Never put a GitHub personal access token in the iPhone app. Use the Boone control token issued by your server.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let serverSettings {
                    Section("Server Status") {
                        LabeledContent("Repository", value: serverSettings.repository ?? "—")
                        LabeledContent("GitHub Actions", value: serverSettings.githubConfigured ? "Configured" : "Not configured")
                        LabeledContent("Max upload", value: ByteCountFormatter.string(fromByteCount: serverSettings.maxBytes, countStyle: .file))
                        LabeledContent("AI provider", value: serverSettings.aiProvider)
                        LabeledContent("Auth required", value: serverSettings.authRequired ? "Yes" : "No")
                    }
                }

                Section("Build") {
                    Toggle("Build unsigned IPA by default", isOn: $buildUnsignedByDefault)
                    Picker("Preferred export method", selection: $preferredExportMethod) {
                        ForEach(ExportMethod.allCases, id: \.self) { method in
                            Text(method.displayName).tag(method.rawValue)
                        }
                    }
                    Text("Unsigned IPAs are produced without Apple credentials and are not directly installable on stock iOS until you re-sign them with your certificate and profile.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Section("Signing") {
                    if let signing {
                        LabeledContent("Unsigned export", value: signing.unsignedAvailable ? "Available" : "Unavailable")
                        LabeledContent("Signed export", value: signing.signedReady ? "Ready" : "Missing secrets")
                        if !signing.missingSecrets.isEmpty {
                            Text("Missing: \(signing.missingSecrets.joined(separator: ", "))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Text(signing.note)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        Text("Connect to the backend to load signing readiness.")
                            .foregroundStyle(.secondary)
                    }
                }

                Section("Environment") {
                    LabeledContent("Xcode required", value: "26 or later")
                    LabeledContent("iOS SDK", value: "26 or later")
                    LabeledContent("Deployment target", value: "iOS 17.0")
                    LabeledContent("Default runner", value: "macOS 26 (GitHub Actions)")
                }

                Section("Limitations") {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("• Closed-source App Store apps cannot be rebuilt 1:1 from an IPA — Boone builds from source when source is present.")
                        Text("• An unsigned IPA does not install until you re-sign it.")
                        Text("• There is no interactive Simulator in this app; builds and unit tests run on the cloud Mac / macOS worker.")
                        Text("• Large uploads use chunked resumable transfer (default server max 2 GiB unless lowered by BOONE_MAX_BYTES).")
                    }
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                }

                Section("About") {
                    LabeledContent("App", value: "Boone")
                    LabeledContent("Version", value: "1.0.0 (1)")
                    Text("Boone is a mobile-controlled iOS inspection, modification, and Xcode build platform.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Settings")
            .task {
                await refreshServerInfo()
            }
        }
    }

    private func testConnection() async {
        BooneConfiguration.shared.serverURLString = serverURL
        BooneConfiguration.shared.controlToken = controlToken
        isTesting = true
        defer { isTesting = false }
        do {
            let health = try await workspace.fetchHealth()
            connectionMessage = health.ok
                ? "Connected to Boone \(health.version). Max upload \(ByteCountFormatter.string(fromByteCount: health.maxBytes ?? 0, countStyle: .file))."
                : "Backend responded but reported not OK."
            await refreshServerInfo()
        } catch {
            connectionMessage = error.localizedDescription
        }
    }

    private func refreshServerInfo() async {
        do {
            async let settings = workspace.fetchSettings()
            async let sign = workspace.fetchSigningStatus()
            serverSettings = try await settings
            signing = try await sign
        } catch {
            // Keep existing UI; connection test surfaces errors explicitly.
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
