import AppKit
import PrivacyCore
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class Workbench: ObservableObject {
    enum Stage: String, CaseIterable {
        case document = "Документы"
        case task = "Задача"
        case preview = "Проверка замен"
        case processing = "Обработка"
        case result = "Результат"

        var icon: String {
            switch self {
            case .document: "tray.and.arrow.down"
            case .task: "text.alignleft"
            case .preview: "lock.shield"
            case .processing: "paperplane"
            case .result: "doc.badge.checkmark"
            }
        }
    }

    struct Document: Identifiable, Sendable {
        let id = UUID()
        let name: String
        var text: String
    }

    nonisolated static let defaultTask = "Проанализируй документ. Выдели существенные условия, риски и вопросы для уточнения."
    nonisolated private static let characterLimit = 100_000

    @Published private(set) var documents: [Document] = []
    @Published var selectedDocument: Document.ID?
    @Published var instruction = defaultTask {
        didSet { if instruction != oldValue { invalidatePreview() } }
    }
    @Published private(set) var stage: Stage = .document
    @Published private(set) var draft: PrivacyDraft?
    @Published private(set) var reviewed = false
    @Published private(set) var answer = ""
    @Published private(set) var working = ""
    @Published private(set) var notice = ""
    @Published private(set) var error: String?
    private var operation: Task<Void, Never>?

    var busy: Bool { operation != nil }
    var hasText: Bool { documents.contains { !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } }
    var exceedsPreparationLimit: Bool { Self.source(from: documents).count > Self.characterLimit }
    var currentDocument: Document? { documents.first { $0.id == selectedDocument } }
    var currentText: String {
        get { currentDocument?.text ?? "" }
        set {
            guard let index = documents.firstIndex(where: { $0.id == selectedDocument }), documents[index].text != newValue else { return }
            documents[index].text = newValue
            invalidatePreview()
        }
    }

    nonisolated private static func source(from documents: [Document]) -> String {
        let texts = documents.map(\.text).filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        if texts.count <= 1 { return texts.first ?? "" }
        return texts.enumerated().map { "Документ \($0.offset + 1)\n\($0.element)" }.joined(separator: "\n\n")
    }

    private func invalidatePreview() {
        draft = nil
        reviewed = false
        answer = ""
        notice = ""
        error = nil
    }

    func completed(_ step: Stage) -> Bool {
        switch step {
        case .document: hasText
        case .task: stage == .preview || draft != nil
        case .preview: reviewed
        case .processing: !answer.isEmpty
        case .result: !answer.isEmpty
        }
    }

    func canOpen(_ step: Stage) -> Bool {
        if busy { return false }
        switch step {
        case .document: return true
        case .task: return hasText
        case .preview: return draft != nil || stage == .preview
        case .processing: return reviewed && draft != nil
        case .result: return !answer.isEmpty
        }
    }

    func open(_ step: Stage) {
        guard step != stage, canOpen(step) else { return }
        error = nil
        notice = ""
        stage = step
    }

    func newWorkflow() {
        guard !busy else { return }
        documents = []
        selectedDocument = nil
        instruction = Self.defaultTask
        invalidatePreview()
        stage = .document
    }

    private func perform(_ label: String, run: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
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

    func showError(_ message: String) { error = message; notice = "" }

    func openDocuments() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .plainText, .commaSeparatedText, UTType(filenameExtension: "docx")!]
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        if panel.runModal() == .OK { load(panel.urls) }
    }

    func addTextDocument() {
        guard !busy else { return }
        let document = Document(name: "Текст из буфера", text: NSPasteboard.general.string(forType: .string) ?? "")
        documents.append(document)
        selectedDocument = document.id
        invalidatePreview()
    }

    func removeDocument(_ id: Document.ID) {
        guard !busy else { return }
        documents.removeAll { $0.id == id }
        if selectedDocument == id { selectedDocument = documents.first?.id }
        invalidatePreview()
    }

    func load(_ urls: [URL]) {
        guard !urls.isEmpty, urls.allSatisfy(\.isFileURL) else { return }
        perform(urls.count == 1 ? "Читаю документ на Mac…" : "Открываю файлы на Mac…") { [self] in
            let job = Task.detached(priority: .userInitiated) {
                var added: [Document] = []
                for url in urls {
                    try Task.checkCancellation()
                    do {
                        let text = try LocalDocument.read(url)
                        added.append(Document(name: url.lastPathComponent, text: text))
                    } catch is CancellationError {
                        throw CancellationError()
                    } catch {
                        throw PrivacyError("\(url.lastPathComponent): \(error.localizedDescription)")
                    }
                }
                return added
            }
            let added = try await withTaskCancellationHandler(operation: { try await job.value }, onCancel: { job.cancel() })
            try Task.checkCancellation()
            documents.append(contentsOf: added)
            selectedDocument = added.first?.id
            invalidatePreview()
            stage = .document
        }
    }

    func prepare(address: String, model: String) {
        guard !busy, hasText, !instruction.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        guard !exceedsPreparationLimit else {
            showError("Общий объём превышает 100 000 знаков. Сократите текст или вынесите часть файлов в другой процесс.")
            return
        }
        if draft != nil { open(.preview); return }
        stage = .preview
        perform("Готовлю локальную проверку…") { [self] in
            let connection = try OllamaConnection(address: address)
            let prepared = try await connection.prepare(task: instruction, document: Self.source(from: documents), model: model) { done, total in
                self.working = "Ollama проверяет фрагмент \(done) из \(total)…"
            }
            try Task.checkCancellation()
            draft = prepared
        }
    }

    func conceal(_ text: String) -> Bool {
        do {
            guard !busy, var prepared = draft else { return false }
            try prepared.conceal(text)
            draft = prepared
            reviewed = false
            answer = ""
            error = nil
            return true
        } catch { self.error = error.localizedDescription; return false }
    }

    func continueAfterReview() {
        guard !busy, let draft else { return }
        do {
            _ = try draft.reviewedPayload()
            reviewed = true
            open(.processing)
        } catch { self.error = error.localizedDescription }
    }

    func send(address: String, model: String) {
        guard stage == .processing, reviewed, let prepared = draft else { return }
        perform("aiagent обрабатывает обезличенный текст…") { [self] in
            let connection = try AiagentConnection(address: address)
            let token = try ProviderKeychain.read(connection.credentialAccount) ?? ""
            let response = try await connection.ask(prepared.reviewedPayload(), model: model, token: token)
            try Task.checkCancellation()
            answer = try prepared.restore(response)
            stage = .result
        }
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
