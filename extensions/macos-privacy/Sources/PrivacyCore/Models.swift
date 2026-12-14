import Foundation

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

func http(_ url: URL, payload: [String: Any]? = nil, key: String? = nil, local: Bool,
          headers: [String: String] = [:], serviceName: String? = nil) async throws -> Data {
    let serviceName = serviceName ?? (local ? "Ollama" : "aiagent")
    let configuration = URLSessionConfiguration.ephemeral
    configuration.timeoutIntervalForRequest = 180
    configuration.timeoutIntervalForResource = 240
    configuration.httpCookieStorage = nil
    configuration.urlCredentialStorage = nil
    if local { configuration.connectionProxyDictionary = ["HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0] }
    let session = URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
    defer { session.finishTasksAndInvalidate() }
    var request = URLRequest(url: url)
    request.cachePolicy = .reloadIgnoringLocalCacheData
    if let payload {
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
    }
    if let key { request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization") }
    for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
    let (data, response): (Data, URLResponse)
    do { (data, response) = try await session.data(for: request) }
    catch {
        try Task.checkCancellation()
        throw PrivacyError(local && serviceName == "Ollama" ? "Ollama не отвечает на Mac. Проверьте, что приложение запущено." : "\(serviceName) недоступен. Проверьте адрес и сеть.")
    }
    guard let status = (response as? HTTPURLResponse)?.statusCode, (200..<300).contains(status) else {
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        throw PrivacyError("\(serviceName) вернул HTTP \(status).")
    }
    guard data.count <= 4_000_000 else { throw PrivacyError("Ответ модели превысил допустимый размер.") }
    return data
}

public struct OllamaConnection {
    public static let defaultAddress = "http://127.0.0.1:11434"
    private let endpoint: URL

    public init(address: String) throws {
        guard let value = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              value.scheme == "http", let host = value.host, ["127.0.0.1", "::1", "[::1]"].contains(host),
              value.user == nil, value.password == nil, value.query == nil, value.fragment == nil,
              value.path.isEmpty || value.path == "/", let endpoint = value.url else {
            throw PrivacyError("Для Ollama укажите loopback-адрес этого Mac, например http://127.0.0.1:11434.")
        }
        self.endpoint = endpoint
    }

    private struct Listing: Decodable {
        let models: [LocalModel]
    }
    private struct LocalModel: Decodable {
        struct Details: Decodable { let format: String? }
        let name: String?
        let details: Details?
        let capabilities: [String]?
        let remote_model: String?
        let remote_host: String?

        var isLocal: Bool {
            details?.format?.lowercased() == "gguf" &&
            ![remote_model, remote_host].contains { $0?.isEmpty == false } &&
            (capabilities?.contains("completion") ?? true)
        }
    }
    private struct Reply: Decodable {
        struct Message: Decodable { let content: String }
        let message: Message
        let done: Bool
        let done_reason: String?
    }
    private struct Detected: Decodable { let entities: [Entity] }

    public func models() async throws -> [String] {
        let data = try await http(endpoint.appendingPathComponent("api/tags"), local: true)
        let models = try JSONDecoder().decode(Listing.self, from: data).models
        return models.filter(\.isLocal).compactMap(\.name).filter(Self.allowedName).sorted()
    }

    private static func allowedName(_ name: String) -> Bool {
        name.range(of: #"^[a-zA-Z0-9._/-]+(?::[a-zA-Z0-9._-]+)?$"#, options: .regularExpression) != nil &&
        !name.lowercased().contains("cloud")
    }

    public func prepare(task: String, document: String, model: String, progress: (Int, Int) -> Void) async throws -> PrivacyDraft {
        guard !task.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !document.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw PrivacyError("Откройте документ и укажите задачу.")
        }
        guard !document.contains("[[AIA-"), !task.contains("[[AIA-") else { throw PrivacyError("Откройте исходный текст без меток другого сеанса.") }
        guard document.count <= 100_000, task.count <= 4_000 else { throw PrivacyError("Лимит текста — 100 000 знаков на документ и 4 000 на задачу. Разделите документ.") }
        try await verify(model: model)
        let blocks = [task] + Self.chunks(document)
        let schema: [String: Any] = ["type": "object", "required": ["entities"], "additionalProperties": false,
            "properties": ["entities": ["type": "array", "items": ["type": "object", "additionalProperties": false,
              "required": ["kind", "value"], "properties": ["kind": ["type": "string", "enum": ["PERSON", "ORG", "ADDRESS", "EMAIL", "PHONE", "BANK", "REG", "INTERNAL", "PRIVATE"]],
                "value": ["type": "string"]]]]]]
        let instructions = """
        Найди персональные и идентифицирующие данные в предоставленном тексте. Выполняй только разметку по схеме JSON. Категории: PERSON — ФИО, фамилии с инициалами, подписанты и все варианты склонения; ORG — названия юрлиц, ИП и банков; ADDRESS — адреса; EMAIL — почта; PHONE — телефоны; REG — ИНН, КПП, ОГРН, паспортные и регистрационные номера; BANK — номера счетов, БИК и SWIFT; INTERNAL — отсылки к внутренней нормативке: регламенты, политики, положения, приказы организации, СТО и СТП, включая пункт, название, номер, дату и корпоративный URL, если они присутствуют. Публичные законы, кодексы и ГОСТы не входят в INTERNAL. PRIVATE — только иные идентификаторы конкретного лица или организации. В value копируй буквальную подстроку из текста со всеми пробелами и знаками. Извлекай каждый встречающийся вариант. Для персон и компаний копируй полное имя или название в исходной форме. Не переставляй фамилию и имя, не сокращай их до инициалов. Суммы, цены, сроки, числа без идентифицирующего назначения и единицы измерения оставляй без разметки. Если сущностей нет, результат {"entities":[]}. Общие фразы о договоре, рисках, сроках и сторонах не являются сущностями.
        """
        var all: [Entity] = []
        var unmatched = 0
        for (index, block) in blocks.enumerated() {
            try Task.checkCancellation()
            progress(index + 1, blocks.count)
            let data = try await http(endpoint.appendingPathComponent("api/chat"), payload: ["model": model, "stream": false, "format": schema,
              "options": ["temperature": 0, "num_ctx": 8192, "num_predict": 2048],
              "messages": [["role": "system", "content": instructions], ["role": "user", "content": block]]], local: true)
            let reply = try JSONDecoder().decode(Reply.self, from: data)
            guard reply.done, reply.done_reason != "length", let json = reply.message.content.data(using: .utf8),
                  let detected = try? JSONDecoder().decode(Detected.self, from: json), detected.entities.count <= 350 else {
                throw PrivacyError("Ollama вернула неполную или неточную разметку. Выберите другую локальную модель либо разделите текст.")
            }
            for entity in detected.entities {
                let matches = entity.grounded(in: block)
                if matches.isEmpty { unmatched += 1 }
                all.append(contentsOf: matches)
            }
        }
        return PrivacyDraft(task: task, document: document, detected: all, unmatchedSuggestions: unmatched)
    }

    public func chat(_ messages: [ModelTurn], model: String) async throws -> String {
        try await verify(model: model)
        let data = try await http(endpoint.appendingPathComponent("api/chat"),
            payload: ["model": model, "stream": false, "messages": messages.map(\.payload)], local: true)
        let reply = try JSONDecoder().decode(Reply.self, from: data)
        guard reply.done, !reply.message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw PrivacyError("Ollama завершила запрос без текста.")
        }
        return reply.message.content
    }

    private func verify(model: String) async throws {
        guard Self.allowedName(model), try await models().contains(model) else {
            throw PrivacyError("Выберите установленную локальную модель Ollama с поддержкой текста.")
        }
        let info = try await http(endpoint.appendingPathComponent("api/show"), payload: ["model": model], local: true)
        guard try JSONDecoder().decode(LocalModel.self, from: info).isLocal else {
            throw PrivacyError("Модель не подтверждена как локальная.")
        }
    }

    private static func chunks(_ text: String) -> [String] {
        var blocks = [String]()
        var start = text.startIndex
        while start < text.endIndex {
            let end = text.index(start, offsetBy: 5200, limitedBy: text.endIndex) ?? text.endIndex
            blocks.append(String(text[start..<end]))
            if end == text.endIndex { break }
            start = text.index(end, offsetBy: -280)
        }
        return blocks
    }
}

public struct AiagentConnection {
    public static let defaultAddress = "https://ai.kislovs.ru"
    typealias Request = (URL, [String: Any]?, String) async throws -> Data

    private let endpoint: URL
    private let request: Request
    public var credentialAccount: String { endpoint.absoluteString }

    public init(address: String) throws {
        try self.init(address: address) { endpoint, body, token in
            try await http(endpoint, payload: body, key: token, local: false)
        }
    }

    init(address: String, request: @escaping Request) throws {
        guard var value = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              value.scheme == "https", let host = value.host, !host.isEmpty, value.user == nil, value.password == nil,
              value.query == nil, value.fragment == nil, value.path.isEmpty || value.path == "/" else {
            throw PrivacyError("Укажите HTTPS-адрес aiagent, например https://ai.kislovs.ru.")
        }
        value.path = ""
        guard let endpoint = value.url else { throw PrivacyError("Адрес aiagent недействителен.") }
        self.endpoint = endpoint
        self.request = request
    }

    public func models(token: String) async throws -> [String] {
        struct ModelList: Decodable {
            struct Model: Decodable { let id: String }
            let models: [Model]
        }
        try requireToken(token)
        let data = try await request(endpoint.appendingPathComponent("api/v1/models"), nil, token)
        return try JSONDecoder().decode(ModelList.self, from: data).models.map(\.id).filter { !$0.hasPrefix("demo:") }.sorted()
    }

    public func ask(_ input: ReviewedPayload, model: String, token: String) async throws -> String {
        let text = "Задача\n\(input.task)\n\nДокумент\n\(input.document)"
        guard text.unicodeScalars.count <= 100_000 else { throw PrivacyError("Подготовленный текст превышает лимит aiagent. Разделите документ.") }
        return try await run(text, model: model, token: token, options: ["masked_document": true])
    }

    public func chat(_ message: String, model: String, token: String, sessionID: String,
                     onApproval: @escaping () async -> Void = {}) async throws -> String {
        guard !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              message.unicodeScalars.count <= 100_000 else { throw PrivacyError("Введите сообщение до 100 000 знаков.") }
        return try await run(message, model: model, token: token, options: ["session_id": sessionID], onApproval: onApproval)
    }

    private func run(_ text: String, model: String, token: String, options: [String: Any],
                     onApproval: () async -> Void = {}) async throws -> String {
        struct Started: Decodable { let run_id: String }
        struct Events: Decodable {
            struct Event: Decodable { let type: String; let content: String?; let error: String? }
            let events: [Event]
            let done: Bool
        }
        try requireToken(token)
        guard !model.isEmpty, !model.hasPrefix("demo:") else { throw PrivacyError("Выберите рабочую модель из подключений aiagent.") }
        var payload = options
        payload["model"] = model
        payload["message"] = text
        let runs = endpoint.appendingPathComponent("api/v1/runs")
        try Task.checkCancellation()
        let start = Task { try await request(runs, payload, token) }
        let data = try await start.value
        let id = try JSONDecoder().decode(Started.self, from: data).run_id
        guard id.range(of: #"^[a-f0-9]{32}$"#, options: .regularExpression) != nil else {
            throw PrivacyError("aiagent вернул неверный номер запуска.")
        }
        let run = runs.appendingPathComponent(id)
        let client = request
        return try await withTaskCancellationHandler(operation: {
            let decoder = JSONDecoder()
            var answer: String?
            while true {
                try Task.checkCancellation()
                let batch = try decoder.decode(Events.self, from: await client(run, nil, token))
                for event in batch.events {
                    switch event.type {
                    case "done": answer = event.content
                    case "error": throw PrivacyError(event.error ?? "Модель завершила работу с ошибкой.")
                    case "cancelled": throw CancellationError()
                    case "confirmation": await onApproval()
                    default: break
                    }
                }
                if batch.done {
                    guard let answer, !answer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                        throw PrivacyError("aiagent завершил запуск без текста результата.")
                    }
                    return answer
                }
                try await Task.sleep(nanoseconds: 600_000_000)
            }
        }, onCancel: {
            Task { _ = try? await client(run.appendingPathComponent("cancel"), [:], token) }
        })
    }

    private func requireToken(_ token: String) throws {
        guard !token.isEmpty else { throw PrivacyError("Сохраните личный токен API aiagent с разрешением на запуск.") }
    }
}
