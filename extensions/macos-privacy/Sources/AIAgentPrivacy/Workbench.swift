import AppKit
import PrivacyCore
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class Workbench: ObservableObject {
    enum Stage: String, CaseIterable {
        case document = "Документ", preview = "Проверка", result = "Результат"
    }

    @Published var source = "" { didSet { if source != oldValue { invalidate() } } }
    @Published var instruction = "Проанализируй документ. Выдели существенные условия, риски и вопросы для уточнения." {
        didSet { if instruction != oldValue { invalidate() } }
    }
    @Published var stage: Stage = .document
    @Published var fileName = ""
    @Published var localModels: [String] = []
    @Published var aiagentModels: [String] = []
    @Published var draft: PrivacyDraft?
    @Published var answer = ""
    @Published var working = ""
    @Published var notice = ""
    @Published var error: String?
    private var operation: Task<Void, Never>?

    private func invalidate() {
        draft = nil
        answer = ""
        stage = .document
        notice = ""
    }

    private func perform(_ label: String, run: @escaping @MainActor () async throws -> Void) {
        guard operation == nil else { return }
        working = label
        notice = ""
        error = nil
        operation = Task {
            defer { working = ""; operation = nil }
            do { try await run() }
            catch is CancellationError { notice = "Операция остановлена" }
            catch { self.error = error.localizedDescription }
        }
    }

    func stop() { operation?.cancel() }

    func checkOllama(address: String, selection: Binding<String>) {
        perform("Подключаюсь к Ollama…") { [self] in
            localModels = try await OllamaConnection(address: address).models()
            try Task.checkCancellation()
            if !localModels.contains(selection.wrappedValue), let first = localModels.first {
                selection.wrappedValue = first
            }
            notice = localModels.isEmpty ? "Ollama доступна. Установите локальную текстовую модель." : "Ollama подключена"
        }
    }

    func checkAiagent(address: String, selection: Binding<String>) {
        perform("Загружаю модели aiagent…") { [self] in
            let connection = try AiagentConnection(address: address)
            let token = try ProviderKeychain.read(connection.credentialAccount) ?? ""
            aiagentModels = try await connection.models(token: token)
            try Task.checkCancellation()
            if !aiagentModels.contains(selection.wrappedValue), let first = aiagentModels.first {
                selection.wrappedValue = first
            }
            notice = aiagentModels.isEmpty ? "aiagent подключён. В профиле пока нет доступных текстовых моделей." : "aiagent подключён"
        }
    }

    func resetAiagentModels() { aiagentModels = [] }

    func openDocument() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .plainText, .commaSeparatedText, UTType(filenameExtension: "docx")!]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        if panel.runModal() == .OK, let url = panel.url { load(url) }
    }

    func load(_ url: URL) {
        perform("Читаю документ на Mac…") { [self] in
            let job = Task.detached(priority: .userInitiated) { try LocalDocument.read(url) }
            let text = try await withTaskCancellationHandler(operation: { try await job.value }, onCancel: { job.cancel() })
            try Task.checkCancellation()
            source = text
            fileName = url.lastPathComponent
            stage = .document
        }
    }

    func prepare(address: String, model: String) {
        draft = nil
        answer = ""
        perform("Запускаю локальную проверку…") { [self] in
            let connection = try OllamaConnection(address: address)
            let prepared = try await connection.prepare(task: instruction, document: source, model: model) { done, total in
                self.working = "Ollama проверяет фрагмент \(done) из \(total)…"
            }
            try Task.checkCancellation()
            draft = prepared
            stage = .preview
        }
    }

    func conceal(_ text: String) -> Bool {
        do {
            guard var prepared = draft else { return false }
            try prepared.conceal(text)
            draft = prepared
            answer = ""
            error = nil
            return true
        } catch { self.error = error.localizedDescription; return false }
    }

    func send(address: String, model: String) {
        guard let prepared = draft else { return }
        perform("aiagent обрабатывает проверенный текст…") { [self] in
            let connection = try AiagentConnection(address: address)
            let token = try ProviderKeychain.read(connection.credentialAccount) ?? ""
            let input = try prepared.reviewedPayload()
            let response = try await connection.ask(input, model: model, token: token)
            try Task.checkCancellation()
            answer = try prepared.restore(response)
            stage = .result
        }
    }

    func saveKey(_ key: String, address: String) -> Bool {
        let key = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else { return false }
        do {
            let account = try AiagentConnection(address: address).credentialAccount
            try ProviderKeychain.save(key, account: account)
            notice = "Токен aiagent сохранён в Связке ключей"
            error = nil
            return true
        } catch { self.error = error.localizedDescription; return false }
    }

    func removeKey(address: String) {
        do {
            try ProviderKeychain.delete(AiagentConnection(address: address).credentialAccount)
            resetAiagentModels()
            notice = "Токен aiagent удалён из Связки ключей"
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func saveWord() {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [UTType(filenameExtension: "docx")!]
        panel.nameFieldStringValue = "Результат aiagent.docx"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            try LocalDocument.saveWord(answer, to: url)
            notice = "Результат сохранён в Word"
        } catch { self.error = error.localizedDescription }
    }
}
