import PrivacyCore
import SwiftUI

@MainActor
final class MacChat: ObservableObject {
    struct Message: Codable, Identifiable {
        let id = UUID()
        let text: String
        let sent: Bool

        private enum CodingKeys: String, CodingKey { case text, sent }
    }

    struct Conversation: Codable, Identifiable {
        let id: UUID
        let target: String
        var messages: [Message]

        var title: String {
            let first = messages.first?.text.split(whereSeparator: \.isWhitespace).joined(separator: " ") ?? ""
            return first.isEmpty ? "Диалог" : String(first.prefix(70))
        }
    }

    @Published private(set) var conversations: [Conversation] = []
    @Published private(set) var selected: UUID?
    @Published var input = ""
    @Published var error: String?
    @Published private(set) var historyError: String?
    @Published private(set) var status = ""
    @Published private(set) var busy = false
    private var operation: Task<Void, Never>?
    private let historyURL: URL?
    private var drafts: [UUID: String] = [:]
    private var historyReadable = true

    var title: String { current?.title ?? "Новый диалог" }
    var messages: [Message] { current?.messages ?? [] }
    private var current: Conversation? { conversations.first { $0.id == selected } }

    init() {
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        let identifier = Bundle.main.bundleIdentifier ?? "ru.kislovs.aiagent.privacy"
        historyURL = folder?.appendingPathComponent(identifier).appendingPathComponent("chats.json")
        if let historyURL, FileManager.default.fileExists(atPath: historyURL.path) {
            do {
                conversations = try JSONDecoder().decode([Conversation].self, from: Data(contentsOf: historyURL))
            } catch {
                historyReadable = false
                historyError = "Сохранённая история не открывается. Новые диалоги доступны до закрытия приложения."
            }
        }
    }

    func newChat() {
        guard !busy else { return }
        rememberDraft()
        selected = nil
        input = ""
        status = ""
        error = nil
    }

    func openChat(_ id: UUID) {
        guard !busy, id != selected, conversations.contains(where: { $0.id == id }) else { return }
        rememberDraft()
        selected = id
        input = drafts[id] ?? ""
        status = ""
        error = nil
    }

    private func rememberDraft() {
        if let selected { drafts[selected] = input }
    }

    private func append(_ message: Message, to id: UUID, at target: String) {
        var conversation: Conversation
        if let existing = conversations.first(where: { $0.id == id }) {
            conversation = existing
        } else {
            conversation = Conversation(id: id, target: target, messages: [])
        }
        conversation.messages.append(message)
        conversations = [conversation] + conversations.filter { $0.id != id }
        saveHistory()
    }

    private func saveHistory() {
        guard let historyURL, historyReadable else { return }
        do {
            let directory = historyURL.deletingLastPathComponent()
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            // Protect the temporary file created by the atomic write from other local accounts.
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
            let data = try JSONEncoder().encode(conversations)
            try data.write(to: historyURL, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: historyURL.path)
            historyError = nil
        } catch {
            historyError = "Не удалось сохранить историю на Mac."
        }
    }

    func send(target: DesktopModelTarget) {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, !text.isEmpty else { return }
        do {
            let account = target.account
            if let current, current.target != account {
                throw PrivacyError("Для другого сервера начните новый диалог.")
            }
            let id = selected ?? UUID()
            selected = id
            error = nil
            busy = true
            status = "Модель готовит ответ…"
            let history = messages.suffix(14).map {
                ModelTurn($0.sent ? .user : .assistant, String($0.text.prefix(4000)))
            }
            let sent = Message(text: text, sent: true)
            append(sent, to: id, at: account)
            drafts[id] = nil
            input = ""
            operation = Task {
                defer { busy = false; operation = nil }
                do {
                    let answer = try await target.chat(text, history: history, sessionID: id.uuidString) {
                        self.waitForApproval()
                    }
                    append(Message(text: answer, sent: false), to: id, at: account)
                    status = ""
                } catch is CancellationError {
                    status = "Запрос остановлен"
                } catch {
                    self.error = error.localizedDescription
                    status = ""
                }
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    func stop() { operation?.cancel() }

    private func waitForApproval() { status = "Ожидает подтверждения в веб-версии aiagent" }
}

struct MacChatView: View {
    @ObservedObject var chat: MacChat
    let addDocuments: () -> Void
    @AppStorage("desktopChatSource") private var source: DesktopModelSource = .aiagent
    private var models = DesktopModelSettings()
    @FocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(chat.title).font(.headline).lineLimit(1).accessibilityAddTraits(.isHeader)
                    Text(models.label(source)).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                ModelSourcePicker(source: $source).disabled(chat.busy)
            }
            .padding(.horizontal, 28).padding(.vertical, 16)
            Divider()
            if chat.messages.isEmpty {
                VStack(spacing: 17) {
                    Image(systemName: "bolt.fill")
                        .font(.system(size: 28, weight: .semibold))
                        .foregroundStyle(Color.accentColor)
                        .frame(width: 62, height: 62)
                        .floatingSurface(corner: 19, shadow: 12)
                        .accessibilityHidden(true)
                    Text("С чего начнём?").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                    Text("Напишите сообщение или перетащите документы.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { reader in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 18) {
                            ForEach(chat.messages) { message in
                                VStack(alignment: .leading, spacing: 5) {
                                    Label(message.sent ? "Вы" : "aiagent", systemImage: message.sent ? "person" : "sparkles")
                                        .font(.caption.weight(.semibold))
                                        .foregroundStyle(.secondary)
                                    Text(message.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                                }
                                .padding(.vertical, 10).padding(.horizontal, 14)
                                .background(message.sent ? Color.accentColor.opacity(0.10) : .clear,
                                            in: RoundedRectangle(cornerRadius: 14))
                                .frame(maxWidth: .infinity, alignment: message.sent ? .trailing : .leading)
                                .id(message.id)
                            }
                        }
                        .padding(24)
                        .frame(maxWidth: 920)
                        .frame(maxWidth: .infinity)
                    }
                    .task(id: chat.messages.last?.id) {
                        if let last = chat.messages.last?.id { reader.scrollTo(last, anchor: .bottom) }
                    }
                }
            }
            VStack(alignment: .leading, spacing: 9) {
                if let error = chat.error {
                    HStack {
                        Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                        SettingsLink { Label("Настройки", systemImage: "gearshape") }
                            .buttonStyle(ActionButtonStyle())
                            .controlSize(.small)
                    }
                    .font(.callout)
                }
                if let error = chat.historyError {
                    Text(error).font(.caption).foregroundStyle(.secondary)
                }
                if !chat.status.isEmpty {
                    HStack {
                        if chat.busy { ProgressView().controlSize(.small) }
                        Text(chat.status).font(.callout).foregroundStyle(.secondary)
                    }
                }
                ZStack(alignment: .topLeading) {
                    if chat.input.isEmpty {
                        Text("Сообщение…")
                            .foregroundStyle(.tertiary)
                            .padding(.leading, 5).padding(.top, 1)
                            .accessibilityHidden(true).allowsHitTesting(false)
                    }
                    TextEditor(text: $chat.input)
                        .scrollContentBackground(.hidden)
                        .font(.body)
                        .frame(minHeight: 58, maxHeight: 125)
                        .focused($focused)
                        .accessibilityLabel("Сообщение")
                }
                HStack(spacing: 10) {
                    Button(action: addDocuments) { Label("Открыть документы", systemImage: "paperclip") }
                        .buttonStyle(ActionButtonStyle())
                        .help("Открывается приватный процесс")
                    Spacer()
                    if chat.busy {
                        Button { chat.stop() } label: { Label("Остановить", systemImage: "stop.fill") }
                            .buttonStyle(ActionButtonStyle(.stop))
                    } else {
                        Button {
                            do { chat.send(target: try models.target(source)) }
                            catch { chat.error = error.localizedDescription }
                        } label: { Label("Отправить", systemImage: "arrow.up") }
                        .buttonStyle(ActionButtonStyle(.primary))
                        .keyboardShortcut(.return, modifiers: [.command])
                        .disabled(chat.input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
            .padding(13)
            .floatingSurface(corner: 19, shadow: 15)
            .padding(.horizontal, 26).padding(.bottom, 20)
            .frame(maxWidth: 920)
            .frame(maxWidth: .infinity)
        }
        .onAppear { focused = true }
        .onChange(of: chat.selected) { _, _ in focused = true }
    }
}
