import Foundation

@MainActor
final class WorkspaceViewModel: ObservableObject {
    @Published private(set) var projects: [WorkspaceProject] = []
    @Published var selectedProject: WorkspaceProject?
    @Published private(set) var files: [WorkspaceFileEntry] = []
    @Published var selectedFilePath: String = ""
    @Published var selectedFileContent: String = ""
    @Published private(set) var auditLog: [AuditLogEntry] = []
    @Published private(set) var latestProposal: AIProposal?
    @Published private(set) var lastPatchedIPA: PatchedIPAResult?
    @Published private(set) var isBusy: Bool = false
    @Published var statusMessage: String?
    @Published var errorMessage: String?

    private let service: WorkspaceService

    init(service: WorkspaceService = WorkspaceService()) {
        self.service = service
    }

    func loadProjects() async {
        isBusy = true
        errorMessage = nil
        do {
            projects = try await service.listProjects()
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func importUpload(_ uploadId: String, name: String? = nil) async -> WorkspaceProject? {
        isBusy = true
        errorMessage = nil
        defer { isBusy = false }
        do {
            let proj = try await service.importUpload(uploadId: uploadId, name: name)
            await loadProjects()
            await selectProject(proj.projectId)
            return proj
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    func createGeneratedProject(appName: String, bundleId: String, minimumIOS: String, screens: [(String, String)]) async -> WorkspaceProject? {
        isBusy = true
        errorMessage = nil
        defer { isBusy = false }
        do {
            let proj = try await service.createFromSpec(appName: appName, bundleId: bundleId, minimumIOS: minimumIOS, screens: screens)
            await loadProjects()
            await selectProject(proj.projectId)
            return proj
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    func selectProject(_ projectId: String) async {
        isBusy = true
        errorMessage = nil
        do {
            let proj = try await service.getProject(projectId: projectId)
            selectedProject = proj
            if proj.capabilities?.sourceAvailable == true {
                files = try await service.listFiles(projectId: projectId)
                if let firstEditable = files.first(where: { $0.editable && $0.path.hasSuffix(".swift") }) ?? files.first(where: \.editable) {
                    await openFile(firstEditable.path)
                }
            } else {
                files = []
                selectedFilePath = ""
                selectedFileContent = ""
            }
            auditLog = try await service.fetchAuditLog(projectId: projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func openFile(_ relPath: String) async {
        guard let projectId = selectedProject?.projectId else { return }
        errorMessage = nil
        do {
            let loaded = try await service.readFile(projectId: projectId, path: relPath)
            selectedFilePath = loaded.path
            selectedFileContent = loaded.content
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func saveCurrentFile(reason: String = "Edited on iPhone") async {
        guard let projectId = selectedProject?.projectId, !selectedFilePath.isEmpty else { return }
        isBusy = true
        errorMessage = nil
        do {
            try await service.writeFile(projectId: projectId, path: selectedFilePath, content: selectedFileContent, reason: reason)
            statusMessage = "Saved \(selectedFilePath) (snapshot created)."
            await selectProject(projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func updateConfig(displayName: String, bundleId: String, version: String, buildNumber: String, minIos: String) async {
        guard let projectId = selectedProject?.projectId else { return }
        isBusy = true
        errorMessage = nil
        do {
            let updated = try await service.updateConfig(
                projectId: projectId,
                displayName: displayName,
                bundleId: bundleId,
                version: version,
                buildNumber: buildNumber,
                minIos: minIos
            )
            selectedProject = updated
            statusMessage = "Configuration saved with snapshot."
            auditLog = try await service.fetchAuditLog(projectId: projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func replaceAsset(relPath: String, fileURL: URL) async {
        guard let projectId = selectedProject?.projectId else { return }
        isBusy = true
        errorMessage = nil
        let granted = fileURL.startAccessingSecurityScopedResource()
        defer {
            if granted { fileURL.stopAccessingSecurityScopedResource() }
            isBusy = false
        }
        do {
            let data = try Data(contentsOf: fileURL)
            try await service.replaceAsset(projectId: projectId, path: relPath, data: data)
            statusMessage = "Updated asset \(relPath)."
            await selectProject(projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func createSnapshot(label: String = "manual") async {
        guard let projectId = selectedProject?.projectId else { return }
        do {
            let snap = try await service.createSnapshot(projectId: projectId, label: label)
            statusMessage = "Created snapshot \(snap.snapshotId)."
            await selectProject(projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func restoreSnapshot(_ snapshotId: String) async {
        guard let projectId = selectedProject?.projectId else { return }
        isBusy = true
        errorMessage = nil
        do {
            selectedProject = try await service.restoreSnapshot(projectId: projectId, snapshotId: snapshotId)
            statusMessage = "Restored snapshot \(snapshotId)."
            await selectProject(projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func patchIPA(displayName: String, bundleId: String, version: String, buildNumber: String) async {
        guard let projectId = selectedProject?.projectId else { return }
        isBusy = true
        errorMessage = nil
        do {
            lastPatchedIPA = try await service.patchIPA(
                projectId: projectId,
                displayName: displayName,
                bundleId: bundleId,
                version: version,
                buildNumber: buildNumber
            )
            statusMessage = lastPatchedIPA?.note
            auditLog = try await service.fetchAuditLog(projectId: projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func proposeAI(goal: String) async {
        guard let projectId = selectedProject?.projectId else { return }
        isBusy = true
        errorMessage = nil
        do {
            latestProposal = try await service.proposeAIChanges(projectId: projectId, goal: goal)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }

    func applyLatestProposal() async {
        guard let projectId = selectedProject?.projectId, let prop = latestProposal else { return }
        isBusy = true
        errorMessage = nil
        do {
            let res = try await service.applyAIProposal(projectId: projectId, proposalId: prop.proposalId)
            statusMessage = res.summary
            latestProposal = nil
            await selectProject(projectId)
        } catch {
            errorMessage = error.localizedDescription
        }
        isBusy = false
    }
}
