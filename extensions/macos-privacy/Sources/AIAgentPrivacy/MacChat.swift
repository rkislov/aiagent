import PrivacyCore
import SwiftUI

@MainActor
final class MacChat: ObservableObject {
    struct Message: Identifiable {
        let id = UUID()
        let text: String
        let sent: Bool
    }

    @Published private(set) var messages: [Message] = []
    @Published var input = ""
    @Published var error: String?
    @Published private(set) var status = ""
    @Published private(set) var busy = false
    private var operation: Task<Void, Never>?
    private var sessionID = UUID().uuidString
    private var target: String?

    func newChat() {
        guard !busy else { return }
        messages = []
        input = ""
        status = ""
        error = nil
        target = nil
        sessionID = UUID().uuidString
    }

    func send(address: String, model: String) {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, !text.isEmpty else { return }
        do {
            let connection = try AiagentConnection(address: address)
            let token = try ProviderKeychain.read(connection.credentialAccount) ?? ""
            guard !token.isEmpty else { throw PrivacyError("Сохраните токен aiagent в настройках модели.") }
            let account = connection.credentialAccount
            if let target, target != account {
                throw PrivacyError("Для другого сервера начните новый диалог.")
            }
            target = account
            error = nil
            busy = true
            status = "Модель готовит ответ…"
            let sent = Message(text: text, sent: true)
            messages.append(sent)
            input = ""
            operation = Task {
                defer { busy = false; operation = nil }
                do {
                    let answer = try await connection.chat(text, model: model, token: token, sessionID: sessionID) {
                        self.waitForApproval()
                    }
                    messages.append(Message(text: answer, sent: false))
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
    @AppStorage("aiagentAddress") private var address = AiagentConnection.defaultAddress
    @AppStorage("aiagentModel") private var model = "openai:chat-latest"
    @FocusState private var focused: Bool
    @State private var resetting = false

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Чат").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                    Text(model).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    if chat.messages.isEmpty && chat.input.isEmpty { chat.newChat() }
                    else { resetting = true }
                } label: { Label("Новый диалог", systemImage: "plus") }
                .disabled(chat.busy)
            }
            .padding(.horizontal, 28).padding(.vertical, 16)
            Divider()
            if chat.messages.isEmpty {
                ContentUnavailableView {
                    Label("С чего начнём?", systemImage: "bubble.left.and.bubble.right")
                } description: {
                    Text("Напишите сообщение или перетащите документы для приватной обработки.")
                }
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
                                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                                .frame(maxWidth: .infinity, alignment: message.sent ? .trailing : .leading)
                                .id(message.id)
                            }
                        }
                        .padding(24)
                        .frame(maxWidth: 920)
                        .frame(maxWidth: .infinity)
                    }
                    .onChange(of: chat.messages.last?.id) { _, last in
                        if let last { withAnimation(.easeOut(duration: 0.18)) { reader.scrollTo(last, anchor: .bottom) } }
                    }
                }
            }
            VStack(alignment: .leading, spacing: 9) {
                if let error = chat.error {
                    HStack {
                        Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                        SettingsLink { Text("Настройки") }
                    }
                    .font(.callout)
                }
                if !chat.status.isEmpty {
                    HStack {
                        if chat.busy { ProgressView().controlSize(.small) }
                        Text(chat.status).font(.callout).foregroundStyle(.secondary)
                    }
                }
                TextEditor(text: $chat.input)
                    .scrollContentBackground(.hidden)
                    .font(.body)
                    .frame(minHeight: 64, maxHeight: 98)
                    .padding(8)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                    .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.quaternary) }
                    .focused($focused)
                    .accessibilityLabel("Сообщение")
                HStack {
                    Button(action: addDocuments) { Label("Открыть документы", systemImage: "paperclip") }
                        .help("Открывается приватный процесс")
                    Spacer()
                    if chat.busy {
                        Button { chat.stop() } label: { Label("Остановить", systemImage: "stop.fill") }
                    } else {
                        Button {
                            chat.send(address: address, model: model)
                        } label: { Label("Отправить", systemImage: "arrow.up") }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.return, modifiers: [.command])
                        .disabled(chat.input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
            .padding(.horizontal, 26).padding(.bottom, 20)
            .frame(maxWidth: 920)
            .frame(maxWidth: .infinity)
        }
        .confirmationDialog("Начать новый диалог?", isPresented: $resetting) {
            Button("Начать новый диалог") { chat.newChat(); focused = true }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("В окне откроется беседа с чистым контекстом.")
        }
        .onAppear { focused = true }
    }
}
