import PrivacyCore
import SwiftUI

struct ConnectionsSettings: View {
    enum Tab: Hashable { case local, remote }

    @AppStorage("localModelAddress") private var localAddress = OllamaConnection.defaultAddress
    @AppStorage("localModelName") private var localModel = "llama3.1:8b"
    @AppStorage("aiagentAddress") private var remoteAddress = AiagentConnection.defaultAddress
    @AppStorage("aiagentModel") private var remoteModel = "openai:chat-latest"
    @State private var tab: Tab = .local
    @State private var localModels: [String] = []
    @State private var remoteModels: [String] = []
    @State private var token = ""
    @State private var busy = false
    @State private var notice = ""
    @State private var error: String?

    var body: some View {
        TabView(selection: $tab) {
            VStack(alignment: .leading, spacing: 15) {
                Text("Исходный текст обрабатывается локальной моделью Ollama.")
                    .foregroundStyle(.secondary)
                labeledField("Адрес Ollama", value: $localAddress)
                    .onChange(of: localAddress) { localModels = [] }
                modelField("Модель Ollama", value: $localModel, models: localModels)
                Button("Проверить подключение Ollama", systemImage: "checkmark.circle", action: checkLocal)
                    .buttonStyle(ActionButtonStyle(.primary))
                Spacer(minLength: 0)
            }
            .padding(22)
            .tabItem { Label("Локальная модель", systemImage: "desktopcomputer") }
            .tag(Tab.local)

            VStack(alignment: .leading, spacing: 15) {
                Text("Эта модель отвечает в чате и обрабатывает тексты с проверенными заменами в приватных процессах.")
                    .foregroundStyle(.secondary)
                labeledField("Адрес aiagent", value: $remoteAddress)
                    .onChange(of: remoteAddress) { remoteModels = []; token = "" }
                modelField("Модель aiagent", value: $remoteModel, models: remoteModels)
                SecureField("Личный токен aiagent", text: $token)
                    .textFieldStyle(.roundedBorder)
                Text("Токен хранится в Связке ключей macOS.")
                    .font(.caption).foregroundStyle(.secondary)
                HStack(spacing: 8) {
                    Button("Сохранить", systemImage: "key", action: saveToken)
                        .buttonStyle(ActionButtonStyle(.primary))
                        .accessibilityLabel("Сохранить токен")
                        .disabled(token.isEmpty)
                    Button("Удалить", systemImage: "trash", role: .destructive, action: removeToken)
                        .buttonStyle(ActionButtonStyle())
                        .accessibilityLabel("Удалить токен")
                    Spacer()
                    Button("Проверить подключение", systemImage: "checkmark.circle", action: checkRemote)
                        .buttonStyle(ActionButtonStyle())
                }
                Spacer(minLength: 0)
            }
            .padding(22)
            .tabItem { Label("Модель aiagent", systemImage: "globe") }
            .tag(Tab.remote)
        }
        .disabled(busy)
        .onChange(of: tab) { notice = ""; error = nil }
        .safeAreaInset(edge: .bottom) {
            VStack {
                if busy {
                    HStack { ProgressView().controlSize(.small); Text("Проверяю подключение…") }
                } else if let error {
                    Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                } else if !notice.isEmpty {
                    Label(notice, systemImage: "checkmark.circle").foregroundStyle(.secondary)
                }
            }
            .font(.callout)
            .frame(maxWidth: .infinity, minHeight: 26, alignment: .leading)
            .padding(.horizontal, 22)
            .padding(.bottom, 14)
        }
        .frame(width: 580, height: 356)
    }

    private func labeledField(_ label: String, value: Binding<String>) -> some View {
        LabeledContent(label) {
            TextField(label, text: value).labelsHidden().textFieldStyle(.roundedBorder)
        }
    }

    @ViewBuilder private func modelField(_ label: String, value: Binding<String>, models: [String]) -> some View {
        if models.isEmpty {
            labeledField(label, value: value)
        } else {
            Picker(label, selection: value) {
                ForEach(models, id: \.self) { Text($0).tag($0) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @MainActor private func check(_ operation: @escaping @MainActor () async throws -> String) {
        guard !busy else { return }
        busy = true
        error = nil
        notice = ""
        Task { @MainActor in
            defer { busy = false }
            do { notice = try await operation() }
            catch { self.error = error.localizedDescription }
        }
    }

    private func checkLocal() {
        check {
            localModels = try await OllamaConnection(address: localAddress).models()
            if !localModels.contains(localModel), let first = localModels.first { localModel = first }
            return localModels.isEmpty ? "Ollama доступна. Установите локальную текстовую модель." : "Ollama подключена"
        }
    }

    private func checkRemote() {
        check {
            let connection = try AiagentConnection(address: remoteAddress)
            let saved = try ProviderKeychain.read(connection.credentialAccount) ?? ""
            remoteModels = try await connection.models(token: saved)
            if !remoteModels.contains(remoteModel), let first = remoteModels.first { remoteModel = first }
            return remoteModels.isEmpty ? "aiagent подключён. В профиле пока нет доступных текстовых моделей." : "aiagent подключён"
        }
    }

    private func saveToken() {
        let value = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return }
        do {
            try ProviderKeychain.save(value, account: AiagentConnection(address: remoteAddress).credentialAccount)
            token = ""
            checkRemote()
        } catch { self.error = error.localizedDescription; notice = "" }
    }

    private func removeToken() {
        do {
            try ProviderKeychain.delete(AiagentConnection(address: remoteAddress).credentialAccount)
            remoteModels = []
            error = nil
            notice = "Токен удалён из Связки ключей"
        } catch { self.error = error.localizedDescription; notice = "" }
    }
}
