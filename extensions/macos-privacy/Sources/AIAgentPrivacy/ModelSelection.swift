import PrivacyCore
import SwiftUI

enum DesktopModelSource: String, CaseIterable {
    case aiagent, ollama, direct

    var title: String {
        switch self {
        case .aiagent: "aiagent"
        case .ollama: "Ollama · локально"
        case .direct: "Внешний API"
        }
    }
}

struct DesktopModelSettings: DynamicProperty {
    @AppStorage("localModelAddress") var localAddress = OllamaConnection.defaultAddress
    @AppStorage("localModelName") var localModel = "llama3.1:8b"
    @AppStorage("aiagentAddress") var aiagentAddress = AiagentConnection.defaultAddress
    @AppStorage("aiagentModel") var aiagentModel = "openai:chat-latest"
    @AppStorage("directAPIType") var directAPI: DirectModelAPI = .openai
    @AppStorage("directAPIAddress") var directAddress = DirectModelAPI.openai.defaultAddress
    @AppStorage("directAPIModel") var directModel = ""

    func label(_ source: DesktopModelSource) -> String {
        switch source {
        case .aiagent: aiagentModel
        case .ollama: localModel
        case .direct: directModel.isEmpty ? directAPI.title : directModel
        }
    }

    func target(_ source: DesktopModelSource) throws -> DesktopModelTarget {
        switch source {
        case .ollama:
            return .local(try OllamaConnection(address: localAddress), localModel, localAddress)
        case .aiagent:
            let connection = try AiagentConnection(address: aiagentAddress)
            return .aiagent(connection, aiagentModel, try token(connection.credentialAccount))
        case .direct:
            let connection = try DirectModelConnection(address: directAddress, api: directAPI)
            return .direct(connection, directModel, try token(connection.credentialAccount))
        }
    }

    private func token(_ account: String) throws -> String {
        guard let value = try ProviderKeychain.read(account), !value.isEmpty else {
            throw PrivacyError("Сохраните токен выбранного API в настройках.")
        }
        return value
    }
}

enum DesktopModelTarget {
    case local(OllamaConnection, String, String)
    case aiagent(AiagentConnection, String, String)
    case direct(DirectModelConnection, String, String)

    var account: String {
        switch self {
        case .local(_, _, let address): "ollama:" + address
        case .aiagent(let connection, _, _): connection.credentialAccount
        case .direct(let connection, _, _): connection.credentialAccount
        }
    }

    func chat(_ text: String, history: [ModelTurn], sessionID: String,
              onApproval: @escaping () async -> Void) async throws -> String {
        let turns = history + [ModelTurn(.user, text)]
        switch self {
        case .local(let connection, let model, _):
            return try await connection.chat(turns, model: model)
        case .aiagent(let connection, let model, let token):
            return try await connection.chat(text, model: model, token: token, sessionID: sessionID, onApproval: onApproval)
        case .direct(let connection, let model, let token):
            return try await connection.chat(turns, model: model, token: token)
        }
    }

    func process(_ input: ReviewedPayload) async throws -> String {
        if case .aiagent(let connection, let model, let token) = self {
            return try await connection.ask(input, model: model, token: token)
        }
        let text = "Задача\n" + input.task + "\n\nДокумент\n" + input.document
        return try await chat(text, history: [], sessionID: "", onApproval: {})
    }
}

struct ModelSourcePicker: View {
    @Binding var source: DesktopModelSource

    var body: some View {
        Picker("Источник", selection: $source) {
            ForEach(DesktopModelSource.allCases, id: \.self) { item in
                Text(item.title).tag(item)
            }
        }
        .fixedSize()
    }
}
