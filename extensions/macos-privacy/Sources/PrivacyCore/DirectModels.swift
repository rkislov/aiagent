import Foundation

public struct ModelTurn {
    public enum Role: String { case user, assistant }

    public let role: Role
    public let text: String

    public init(_ role: Role, _ text: String) {
        self.role = role
        self.text = text
    }

    var payload: [String: String] { ["role": role.rawValue, "content": text] }
}

public enum DirectModelAPI: String, CaseIterable {
    case openai, anthropic, gemini

    public var title: String {
        switch self {
        case .openai: "OpenAI-совместимый"
        case .anthropic: "Anthropic"
        case .gemini: "Google Gemini"
        }
    }

    public var defaultAddress: String {
        switch self {
        case .openai: "https://api.openai.com/v1"
        case .anthropic: "https://api.anthropic.com/v1"
        case .gemini: "https://generativelanguage.googleapis.com/v1beta"
        }
    }
}

public struct DirectModelConnection {
    typealias Request = (URL, [String: Any]?, [String: String]) async throws -> Data
    private let api: DirectModelAPI
    private let endpoint: URL
    private let request: Request
    public var credentialAccount: String { "direct:" + api.rawValue + ":" + endpoint.absoluteString }

    public init(address: String, api: DirectModelAPI) throws {
        try self.init(address: address, api: api) { url, payload, headers in
            try await http(url, payload: payload, local: url.scheme == "http", headers: headers, serviceName: "API модели")
        }
    }

    init(address: String, api: DirectModelAPI, request: @escaping Request) throws {
        guard var parts = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.scheme == "https" || parts.scheme == "http" && ["127.0.0.1", "::1", "[::1]"].contains(host) else {
            throw PrivacyError("Укажите базовый HTTPS-адрес API. HTTP доступен только на этом Mac.")
        }
        while parts.path.hasSuffix("/") { parts.path.removeLast() }
        guard let url = parts.url else { throw PrivacyError("Некорректный адрес API.") }
        self.api = api
        self.endpoint = url
        self.request = request
    }

    private func headers(_ token: String) throws -> [String: String] {
        guard token.range(of: #"^[!-~]{1,4096}$"#, options: .regularExpression) != nil else {
            throw PrivacyError("Сохраните токен внешнего API без пробелов.")
        }
        switch api {
        case .openai: return ["Authorization": "Bearer " + token]
        case .anthropic: return ["x-api-key": token, "anthropic-version": "2023-06-01"]
        case .gemini: return ["x-goog-api-key": token]
        }
    }

    public func models(token: String) async throws -> [String] {
        struct Response: Decodable {
            struct Model: Decodable {
                let id: String?
                let name: String?
                let supportedGenerationMethods: [String]?
            }
            let data: [Model]?
            let models: [Model]?
        }
        let decoded = try JSONDecoder().decode(Response.self, from: await request(endpoint.appendingPathComponent("models"), nil, headers(token)))
        if api == .gemini {
            return (decoded.models ?? []).filter { $0.supportedGenerationMethods?.contains("generateContent") == true }
                .compactMap { $0.name }.map { $0.hasPrefix("models/") ? String($0.dropFirst(7)) : $0 }.sorted()
        }
        return (decoded.data ?? []).compactMap(\.id).sorted()
    }

    public func chat(_ messages: [ModelTurn], model: String, token: String) async throws -> String {
        let model = model.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !model.isEmpty, model.count <= 256 else { throw PrivacyError("Укажите идентификатор текстовой модели.") }
        let path: String
        let payload: [String: Any]
        switch api {
        case .openai:
            path = "chat/completions"
            payload = ["model": model, "messages": messages.map(\.payload), "stream": false]
        case .anthropic:
            path = "messages"
            payload = ["model": model, "messages": messages.map(\.payload), "max_tokens": 4096]
        case .gemini:
            let id = model.hasPrefix("models/") ? String(model.dropFirst(7)) : model
            guard id.range(of: #"^[A-Za-z0-9._-]+$"#, options: .regularExpression) != nil else {
                throw PrivacyError("Проверьте идентификатор модели Gemini.")
            }
            path = "models/\(id):generateContent"
            payload = ["contents": messages.map {
                ["role": $0.role == .assistant ? "model" : "user", "parts": [["text": $0.text]]]
            }]
        }
        struct Response: Decodable {
            struct TextPart: Decodable { let text: String?; let type: String?; let thought: Bool? }
            struct Message: Decodable { let content: String? }
            struct Choice: Decodable { let message: Message? }
            struct Candidate: Decodable {
                struct Content: Decodable { let parts: [TextPart]? }
                let content: Content?
            }
            let choices: [Choice]?
            let content: [TextPart]?
            let candidates: [Candidate]?
        }
        let decoded = try JSONDecoder().decode(Response.self, from: await request(endpoint.appendingPathComponent(path), payload, headers(token)))
        let text: String?
        switch api {
        case .openai: text = decoded.choices?.first?.message?.content
        case .anthropic: text = decoded.content?.filter { $0.type == "text" }.compactMap(\.text).joined()
        case .gemini: text = decoded.candidates?.first?.content?.parts?.filter { $0.thought != true }.compactMap(\.text).joined()
        }
        guard let text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw PrivacyError("API модели завершил запрос без текста.")
        }
        return text
    }
}
