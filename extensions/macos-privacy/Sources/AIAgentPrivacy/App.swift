import PrivacyCore
import SwiftUI
import UniformTypeIdentifiers

@main
struct AIAgentPrivacyApp: App {
    var body: some Scene {
        WindowGroup("aiagent · Обезличивание") { WorkspaceView() }
            .defaultSize(width: 1080, height: 740)
    }
}

struct WorkspaceView: View {
    @StateObject private var workbench = Workbench()
    @AppStorage("localModelAddress") private var localAddress = OllamaConnection.defaultAddress
    @AppStorage("localModelName") private var localModel = "llama3.1:8b"
    @AppStorage("aiagentAddress") private var cloudAddress = AiagentConnection.defaultAddress
    @AppStorage("aiagentModel") private var cloudModel = "openai:chat-latest"
    @State private var key = ""
    @State private var fragment = ""
    @State private var showTask = false
    @State private var isDropTarget = false
    private var busy: Bool { !workbench.working.isEmpty }
    private var cloudHost: String { URLComponents(string: cloudAddress)?.host ?? "внешнюю модель" }

    var body: some View {
        HStack(spacing: 0) {
            sidebar
                .frame(width: 276)
                .background(.regularMaterial)
            Divider()
            VStack(alignment: .leading, spacing: 18) {
                header
                stageTabs
                Group {
                    switch workbench.stage {
                    case .document: documentView
                    case .preview: previewView
                    case .result: resultView
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .disabled(busy)
                status
            }
            .padding(24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(minWidth: 850, minHeight: 610)
        .background(Color(nsColor: .windowBackgroundColor))
        .task {
            if workbench.localModels.isEmpty { workbench.checkOllama(address: localAddress, selection: $localModel) }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Обезличивание документов").font(.largeTitle.bold())
            Text("Исходный текст и таблица замен остаются на Mac.")
                .font(.subheadline).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private var stageTabs: some View {
        HStack(spacing: 8) {
            ForEach(Workbench.Stage.allCases, id: \.self) { stage in
                Button { workbench.stage = stage } label: {
                    Label(stage.rawValue, systemImage: stage == .document ? "doc.text" : stage == .preview ? "eye" : "checkmark.circle")
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .foregroundStyle(workbench.stage == stage ? Color.accentColor : .secondary)
                        .background(workbench.stage == stage ? Color.accentColor.opacity(0.13) : Color.clear, in: RoundedRectangle(cornerRadius: 9))
                }
                .buttonStyle(.plain)
                .disabled(busy || (stage == .preview && workbench.draft == nil) || (stage == .result && workbench.answer.isEmpty))
                .accessibilityAddTraits(workbench.stage == stage ? .isSelected : [])
            }
        }
    }

    private var sidebar: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 23) {
                Label("aiagent", systemImage: "lock.doc").font(.title2.bold())
                    .foregroundStyle(Color.accentColor)
                    .padding(.bottom, 3)
                VStack(alignment: .leading, spacing: 10) {
                    Label("Локальная модель", systemImage: "desktopcomputer").font(.headline)
                    Text("Ollama обрабатывает исходный текст.").font(.caption).foregroundStyle(.secondary)
                    field("Адрес Ollama", value: $localAddress)
                    if workbench.localModels.isEmpty {
                        field("Модель Ollama", value: $localModel)
                    } else {
                        Picker("Модель Ollama", selection: $localModel) {
                            ForEach(workbench.localModels, id: \.self) { Text($0).tag($0) }
                        }
                    }
                    Button("Проверить подключение Ollama") { workbench.checkOllama(address: localAddress, selection: $localModel) }
                }
                Divider()
                VStack(alignment: .leading, spacing: 10) {
                    Label("aiagent", systemImage: "globe").font(.headline)
                    Text("Получает только текст из вкладки «Проверка».").font(.caption).foregroundStyle(.secondary)
                    field("Адрес aiagent", value: $cloudAddress)
                        .onChange(of: cloudAddress) { workbench.resetAiagentModels() }
                    if workbench.aiagentModels.isEmpty {
                        field("Модель aiagent", value: $cloudModel)
                    } else {
                        Picker("Модель aiagent", selection: $cloudModel) {
                            ForEach(workbench.aiagentModels, id: \.self) { Text($0).tag($0) }
                        }
                    }
                    SecureField("Личный токен aiagent", text: $key).textFieldStyle(.roundedBorder)
                    HStack {
                        Button("Сохранить токен") {
                            if workbench.saveKey(key, address: cloudAddress) {
                                key = ""
                                workbench.checkAiagent(address: cloudAddress, selection: $cloudModel)
                            }
                        }.disabled(key.isEmpty)
                        Button("Удалить", role: .destructive) { workbench.removeKey(address: cloudAddress) }
                    }
                    Button("Проверить подключение aiagent") { workbench.checkAiagent(address: cloudAddress, selection: $cloudModel) }
                    Text("Токен хранится в Связке ключей macOS.").font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding(20)
        }
        .disabled(busy)
    }

    private func field(_ label: String, value: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            TextField(label, text: value).textFieldStyle(.roundedBorder).labelsHidden()
        }
    }

    private var documentView: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(workbench.fileName.isEmpty ? "Исходный текст" : workbench.fileName, systemImage: "doc")
                    .font(.headline).lineLimit(1).help(workbench.fileName)
                Spacer()
                Button("Открыть файл…", systemImage: "folder") { workbench.openDocument() }
                    .keyboardShortcut("o")
            }
            ZStack(alignment: .topLeading) {
                TextEditor(text: $workbench.source)
                    .scrollContentBackground(.hidden)
                    .font(.body)
                    .accessibilityLabel("Исходный текст")
                if workbench.source.isEmpty {
                    Text("Перетащите DOCX, PDF или текстовый файл. Можно вставить текст.")
                        .foregroundStyle(.secondary).padding(10).allowsHitTesting(false)
                }
            }
            .padding(6)
            .background(.background, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(isDropTarget ? Color.accentColor : .secondary.opacity(0.18), lineWidth: isDropTarget ? 2 : 1))
            .onDrop(of: [.fileURL], isTargeted: $isDropTarget) { providers in
                guard let provider = providers.first else { return false }
                _ = provider.loadObject(ofClass: URL.self) { url, _ in
                    if let url { Task { @MainActor in workbench.load(url) } }
                }
                return true
            }
            Text("Задача для модели").font(.headline)
            TextEditor(text: $workbench.instruction)
                .scrollContentBackground(.hidden).frame(height: 68).padding(6)
                .background(.background, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.secondary.opacity(0.18)))
                .accessibilityLabel("Задача для модели")
            HStack {
                Spacer()
                Button("Обезличить на Mac", systemImage: "lock.shield") { workbench.prepare(address: localAddress, model: localModel) }
                    .buttonStyle(.borderedProminent)
                    .disabled(workbench.source.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    @ViewBuilder private var previewView: some View {
        if let draft = workbench.draft {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text("Текст для отправки").font(.headline)
                    Spacer()
                    Button(showTask ? "Показать документ" : "Показать задачу") { showTask.toggle() }
                }
                if draft.counts.isEmpty {
                    Text("Ollama не нашла данные для замены. Проверьте текст перед отправкой.")
                        .foregroundStyle(.secondary).font(.callout)
                } else {
                    Text(draft.counts.sorted { $0.key.label < $1.key.label }.map { "\($0.key.label) · \($0.value)" }.joined(separator: "   "))
                        .foregroundStyle(.secondary).font(.caption)
                }
                textPanel(showTask ? draft.maskedTask : draft.maskedDocument)
                HStack {
                    TextField("Фрагмент, который нужно скрыть вручную", text: $fragment)
                        .textFieldStyle(.roundedBorder)
                    Button("Заменить") {
                        if workbench.conceal(fragment) { fragment = "" }
                    }.disabled(fragment.isEmpty)
                }
                HStack {
                    Text("Проверьте документ и задачу.").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Отправить в \(cloudHost)", systemImage: "paperplane") { workbench.send(address: cloudAddress, model: cloudModel) }
                        .buttonStyle(.borderedProminent)
                }
            }
        }
    }

    private var resultView: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Результат с восстановленными данными").font(.headline)
            textPanel(workbench.answer)
            HStack {
                Spacer()
                Button("Скопировать", systemImage: "doc.on.doc") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(workbench.answer, forType: .string)
                }
                Button("Сохранить Word…", systemImage: "arrow.down.doc") { workbench.saveWord() }
                    .buttonStyle(.borderedProminent)
            }
        }
    }

    private func textPanel(_ text: String) -> some View {
        ScrollView {
            Text(text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(13)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.background, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.secondary.opacity(0.18)))
    }

    @ViewBuilder private var status: some View {
        if busy {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(workbench.working).font(.callout)
                Spacer()
                Button("Остановить") { workbench.stop() }
            }
            .accessibilityElement(children: .contain)
        } else if let error = workbench.error {
            Label(error, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.red)
                .textSelection(.enabled)
        } else if !workbench.notice.isEmpty {
            Label(workbench.notice, systemImage: "info.circle").font(.callout).foregroundStyle(.secondary)
        }
    }
}
