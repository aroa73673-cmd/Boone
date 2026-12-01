import SwiftUI

struct InspectionReportView: View {
    let report: PackageAnalysisReport

    var body: some View {
        List {
            if let file = report.file {
                Section("File") {
                    LabeledContent("Name", value: file.name)
                    LabeledContent("Size", value: file.sizeHuman)
                    Text("SHA-256: \(file.sha256)")
                        .font(.caption2.monospaced())
                        .textSelection(.enabled)
                }
            }

            if let caps = report.capabilities {
                Section("Capabilities & Limitations") {
                    LabeledContent("Package Kind", value: report.packageKind ?? "unknown")
                    LabeledContent("Source Code Available", value: caps.sourceAvailable ? "Yes" : "No")
                    LabeledContent("Xcode Rebuildable", value: caps.rebuildable ? "Yes" : "No")
                    LabeledContent("Inspect Only", value: caps.inspectOnly ? "Yes" : "No")
                    LabeledContent("Patching Supported", value: caps.patchPossible ? "Yes" : "No")
                    ForEach(caps.limitations, id: \.self) { note in
                        Text("• \(note)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }

            if let app = report.app {
                Section("Application Metadata") {
                    if let bid = app.bundleId { LabeledContent("Bundle ID", value: bid) }
                    if let name = app.displayName ?? app.bundleName { LabeledContent("Name", value: name) }
                    if let ver = app.version { LabeledContent("Version", value: "\(ver) (\(app.build ?? "?"))") }
                    if let minOS = app.minimumVersion { LabeledContent("Minimum iOS", value: minOS) }
                    if let exe = app.executable { LabeledContent("Executable", value: exe) }
                }
            }

            if let proj = report.project, (proj.xcodeprojs?.isEmpty == false || (proj.swiftFileCount ?? 0) > 0) {
                Section("Project Structure") {
                    if let projs = proj.xcodeprojs, !projs.isEmpty {
                        LabeledContent("Projects", value: projs.joined(separator: ", "))
                    }
                    if let schemes = proj.schemes, !schemes.isEmpty {
                        LabeledContent("Schemes", value: schemes.joined(separator: ", "))
                    }
                    if let sc = proj.swiftFileCount {
                        LabeledContent("Swift Files", value: "\(sc)")
                    }
                    if let oc = proj.objcFileCount {
                        LabeledContent("Obj-C Files", value: "\(oc)")
                    }
                    if let deps = proj.dependencies, !deps.isEmpty {
                        LabeledContent("Dependencies", value: deps.joined(separator: ", "))
                    }
                }
            }

            if let binaries = report.binaries, !binaries.isEmpty {
                Section("Mach-O Binaries") {
                    ForEach(binaries) { bin in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(bin.path).font(.subheadline.bold())
                            Text("CPUs: \(bin.cpuNames.joined(separator: ", ")) · \(ByteCountFormatter.string(fromByteCount: bin.sizeBytes, countStyle: .file))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            let keys = (bin.architectures ?? []).flatMap { $0.entitlements?.keys ?? [] }
                            if !keys.isEmpty {
                                Text("Entitlements: \(Set(keys).sorted().joined(separator: ", "))")
                                    .font(.caption2)
                                    .foregroundStyle(.tertiary)
                            }
                        }
                    }
                }
            }

            if let prov = report.provisioning {
                Section("Provisioning Profile") {
                    if let name = prov.name { LabeledContent("Name", value: name) }
                    if let uuid = prov.uuid { LabeledContent("UUID", value: uuid) }
                    if let teams = prov.teamIdentifiers { LabeledContent("Teams", value: teams.joined(separator: ", ")) }
                    if let exp = prov.expirationDate { LabeledContent("Expires", value: exp) }
                    if let expired = prov.expired { LabeledContent("Expired", value: expired ? "Yes" : "No") }
                }
            }

            if let conclusions = report.conclusions, !conclusions.isEmpty {
                Section("Conclusions") {
                    ForEach(conclusions) { item in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.statement).font(.subheadline)
                            Text("\(item.basis) (\(item.confidence)) — \(item.evidence)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
        }
        .navigationTitle("Inspection")
    }
}
