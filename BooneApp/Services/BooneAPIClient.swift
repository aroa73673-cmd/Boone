import Foundation

enum BooneAPIError: LocalizedError, Equatable, Sendable {
    case invalidServerURL
    case unauthorized
    case serverError(status: Int, message: String)
    case invalidResponse
    case network(String)

    var errorDescription: String? {
        switch self {
        case .invalidServerURL:
            return "Backend URL is missing or invalid. Configure it in Settings."
        case .unauthorized:
            return "Unauthorized (401). Check your Boone control token in Settings."
        case let .serverError(status, message):
            return "Server error (\(status)): \(message)"
        case .invalidResponse:
            return "Unexpected response from Boone server."
        case let .network(reason):
            return "Network error: \(reason)"
        }
    }
}

private struct ErrorEnvelope: Decodable {
    let error: String?
}

/// `JSONEncoder.encode` is generic and will not accept `any Encodable`.
/// This box calls the concrete `encode(to:)` so request bodies compile under Swift 6.
private struct AnyEncodable: Encodable {
    private let encodeImpl: (Encoder) throws -> Void

    init(_ value: any Encodable) {
        encodeImpl = { encoder in
            try value.encode(to: encoder)
        }
    }

    func encode(to encoder: Encoder) throws {
        try encodeImpl(encoder)
    }
}

/// Real async HTTP client talking to Boone Control Centre (`tools/boone_control_centre.py`).
final class BooneAPIClient: Sendable {
    private let session: URLSession
    private let configProvider: @Sendable () -> ServerConnectionConfig

    init(
        session: URLSession? = nil,
        configProvider: @escaping @Sendable () -> ServerConnectionConfig = { BooneConfiguration.shared.snapshot() }
    ) {
        if let session {
            self.session = session
        } else {
            let cfg = URLSessionConfiguration.default
            cfg.timeoutIntervalForRequest = 600
            cfg.timeoutIntervalForResource = 7200
            cfg.waitsForConnectivity = true
            self.session = URLSession(configuration: cfg)
        }
        self.configProvider = configProvider
    }

    static func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .custom { decoder in
            let container = try decoder.singleValueContainer()
            let str = try container.decode(String.self)
            let isoFrac = ISO8601DateFormatter()
            isoFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            if let d = isoFrac.date(from: str) { return d }
            let iso = ISO8601DateFormatter()
            iso.formatOptions = [.withInternetDateTime]
            if let d = iso.date(from: str) { return d }
            let normalized = str.replacingOccurrences(of: "+00:00", with: "Z")
            if let d = isoFrac.date(from: normalized) { return d }
            if let d = iso.date(from: normalized) { return d }
            throw DecodingError.dataCorruptedError(in: container, debugDescription: "Invalid ISO date: \(str)")
        }
        return decoder
    }

    func url(for path: String) throws -> URL {
        let cfg = configProvider()
        guard let base = cfg.baseURL else { throw BooneAPIError.invalidServerURL }
        let trimmedPath = path.hasPrefix("/") ? String(path.dropFirst()) : path
        guard let resolved = URL(string: trimmedPath, relativeTo: base.appendingPathComponent("")) ?? URL(string: base.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/" + trimmedPath) else {
            throw BooneAPIError.invalidServerURL
        }
        return resolved
    }

    func makeRequest(
        path: String,
        method: String = "GET",
        jsonBody: Data? = nil,
        headers: [String: String] = [:]
    ) throws -> URLRequest {
        let cfg = configProvider()
        guard let base = cfg.baseURL else { throw BooneAPIError.invalidServerURL }
        let cleanBase = base.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let cleanPath = path.hasPrefix("/") ? path : "/" + path
        guard let fullURL = URL(string: cleanBase + cleanPath) else {
            throw BooneAPIError.invalidServerURL
        }
        var request = URLRequest(url: fullURL)
        request.httpMethod = method
        if !cfg.controlToken.isEmpty {
            request.setValue("Bearer \(cfg.controlToken)", forHTTPHeaderField: "Authorization")
        }
        if let jsonBody {
            request.httpBody = jsonBody
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        for (k, v) in headers {
            request.setValue(v, forHTTPHeaderField: k)
        }
        return request
    }

    func request<T: Decodable>(
        _ type: T.Type,
        path: String,
        method: String = "GET",
        body: (any Encodable)? = nil,
        headers: [String: String] = [:]
    ) async throws -> T {
        let encodedBody = try body.map { try JSONEncoder().encode(AnyEncodable($0)) }
        let req = try makeRequest(path: path, method: method, jsonBody: encodedBody, headers: headers)
        return try await execute(type, request: req)
    }

    func requestRawJSON(
        path: String,
        method: String = "POST",
        jsonObject: [String: Any]
    ) async throws -> Data {
        let data = try JSONSerialization.data(withJSONObject: jsonObject)
        let req = try makeRequest(path: path, method: method, jsonBody: data)
        let (respData, _) = try await perform(req)
        return respData
    }

    func execute<T: Decodable>(_ type: T.Type, request: URLRequest) async throws -> T {
        let (data, _) = try await perform(request)
        do {
            return try Self.makeDecoder().decode(T.self, from: data)
        } catch {
            throw BooneAPIError.invalidResponse
        }
    }

    func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw BooneAPIError.network(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw BooneAPIError.invalidResponse
        }
        if http.statusCode == 401 {
            throw BooneAPIError.unauthorized
        }
        if http.statusCode >= 400 {
            let msg = (try? JSONDecoder().decode(ErrorEnvelope.self, from: data).error)
                ?? String(data: data, encoding: .utf8)?.prefix(300).description
                ?? "HTTP \(http.statusCode)"
            throw BooneAPIError.serverError(status: http.statusCode, message: msg)
        }
        return (data, http)
    }

    func uploadChunk(path: String, data: Data, chunkSHA256: String) async throws -> Data {
        var req = try makeRequest(
            path: path,
            method: "PUT",
            headers: [
                "Content-Type": "application/octet-stream",
                "X-Chunk-SHA256": chunkSHA256,
            ]
        )
        req.httpBody = data
        let (respData, _) = try await perform(req)
        return respData
    }

    /// Streams a server artifact directly to disk without buffering it in RAM.
    func downloadToFile(path: String, destinationURL: URL) async throws -> URL {
        let req = try makeRequest(path: path, method: "GET")
        let tempURL: URL
        let response: URLResponse
        do {
            (tempURL, response) = try await session.download(for: req)
        } catch {
            throw BooneAPIError.network(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw BooneAPIError.invalidResponse
        }
        if http.statusCode == 401 {
            throw BooneAPIError.unauthorized
        }
        if http.statusCode >= 400 {
            let errText = (try? String(contentsOf: tempURL, encoding: .utf8)) ?? "HTTP \(http.statusCode)"
            throw BooneAPIError.serverError(status: http.statusCode, message: String(errText.prefix(300)))
        }
        let fm = FileManager.default
        if fm.fileExists(atPath: destinationURL.path) {
            try fm.removeItem(at: destinationURL)
        }
        try fm.moveItem(at: tempURL, to: destinationURL)
        return destinationURL
    }
}
