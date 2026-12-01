import Foundation
import Security

/// Persists Boone backend connection settings.
/// Server URL lives in UserDefaults; the bearer control token lives in the
/// iOS Keychain (never in source code, logs, or UserDefaults).
struct ServerConnectionConfig: Sendable, Equatable {
    let baseURLString: String
    let controlToken: String

    var baseURL: URL? {
        let trimmed = baseURLString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        return url
    }
}

final class BooneConfiguration: Sendable {
    static let shared = BooneConfiguration()

    private let serverURLKey = "com.boone.app.serverBaseURL"
    private let keychainService = "com.boone.app.control-token"
    private let keychainAccount = "bearer-token"

    var serverURLString: String {
        get { UserDefaults.standard.string(forKey: serverURLKey) ?? "http://127.0.0.1:8787" }
        set { UserDefaults.standard.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: serverURLKey) }
    }

    var controlToken: String {
        get { readKeychainToken() ?? "" }
        set {
            let trimmed = newValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty {
                deleteKeychainToken()
            } else {
                saveKeychainToken(trimmed)
            }
        }
    }

    func snapshot() -> ServerConnectionConfig {
        ServerConnectionConfig(baseURLString: serverURLString, controlToken: controlToken)
    }

    private func saveKeychainToken(_ token: String) {
        let data = Data(token.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: keychainAccount,
        ]
        SecItemDelete(query as CFDictionary)
        var attributes = query
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(attributes as CFDictionary, nil)
    }

    private func readKeychainToken() -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: keychainAccount,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    private func deleteKeychainToken() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: keychainAccount,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
