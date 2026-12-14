import PrivacyCore
import SwiftUI
import UniformTypeIdentifiers

@MainActor
func receiveDocumentDrop(_ providers: [NSItemProvider], onReceive: @escaping ([URL]) -> Void,
                         onError: @escaping (String) -> Void) -> Bool {
    guard !providers.isEmpty else { return false }
    Task { @MainActor in
        var urls: [URL] = []
        for provider in providers {
            let url: URL? = await withCheckedContinuation { continuation in
                _ = provider.loadObject(ofClass: URL.self) { url, _ in continuation.resume(returning: url) }
            }
            guard let url, url.isFileURL else {
                onError("Не удалось открыть перетянутый файл. Выберите его через диалог открытия.")
                return
            }
            urls.append(url)
        }
        onReceive(urls)
    }
    return true
}

enum DocumentWorkflow: String, CaseIterable, Identifiable {
    case mask = "Обезличивание документов"
    case review = "Проверка договора"
    case summary = "Сводка по документам"

    var id: Self { self }

    var icon: String {
        switch self {
        case .mask: "lock.shield"
        case .review: "doc.text.magnifyingglass"
        case .summary: "list.bullet.rectangle"
        }
    }

    var description: String {
        switch self {
        case .mask: "Замените персональные данные и ссылки на внутренние документы. Проверьте замены перед обработкой."
        case .review: "Откройте договор и приложения, чтобы выделить риски, спорные условия и вопросы для уточнения."
        case .summary: "Соберите факты, сроки и обязательства из нескольких документов."
        }
    }

    var task: String {
        switch self {
        case .mask: Workbench.defaultTask
        case .review: "Проверь договор и связанные документы. Перечисли риски, спорные условия и вопросы для уточнения."
        case .summary: "Подготовь краткую сводку документов. Выдели главные факты, сроки и обязательства."
        }
    }
}

struct MacHome: View {
    private enum Page: String, CaseIterable {
        case chat = "Чат"
        case catalog = "Процессы"
        case workflow = "Текущий процесс"
    }

    @StateObject private var workbench = Workbench()
    @StateObject private var chat = MacChat()
    @State private var page: Page = .chat
    @State private var workflow: DocumentWorkflow?
    @State private var pendingWorkflow: DocumentWorkflow?
    @State private var dropping = false

    var body: some View {
        VStack(spacing: 0) {
            switch page {
            case .chat:
                MacChatView(chat: chat) {
                    if workflow == nil { workflow = .mask }
                    page = .workflow
                    workbench.openDocuments()
                }
                .overlay {
                    if dropping {
                        ZStack {
                            RoundedRectangle(cornerRadius: 18).fill(.regularMaterial)
                            Label("Открыть в приватном процессе", systemImage: "lock.doc")
                                .font(.title2.bold())
                        }
                        .padding(18)
                        .allowsHitTesting(false)
                    }
                }
                .onDrop(of: [.fileURL], isTargeted: $dropping) { providers in
                    guard !workbench.busy else { return false }
                    return receiveDocumentDrop(providers, onReceive: { urls in
                        if workflow == nil { workflow = .mask }
                        page = .workflow
                        workbench.load(urls)
                    }, onError: { chat.error = $0 })
                }
            case .catalog:
                catalog
            case .workflow:
                if let workflow {
                    WorkspaceView(workbench: workbench, title: workflow.rawValue, initialTask: workflow.task)
                }
            }
        }
        .frame(minWidth: 855, minHeight: 620)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Picker("Рабочая область", selection: $page) {
                    Text("Чат").tag(Page.chat)
                    Text("Процессы").tag(Page.catalog)
                    if workflow != nil { Text("Текущий процесс").tag(Page.workflow) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            ToolbarItem(placement: .primaryAction) {
                SettingsLink { Label("Настройки", systemImage: "gearshape") }
                    .help("Настройки приложения (⌘,)")
            }
        }
        .confirmationDialog("Начать другой процесс?", isPresented: Binding(
            get: { pendingWorkflow != nil }, set: { if !$0 { pendingWorkflow = nil } }
        )) {
            Button("Начать процесс", role: .destructive) {
                if let pendingWorkflow { start(pendingWorkflow) }
                pendingWorkflow = nil
            }
            Button("Оставить текущий", role: .cancel) { pendingWorkflow = nil }
        } message: {
            Text("Документы, замены и результат текущего процесса будут очищены из окна.")
        }
    }

    private var catalog: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Процессы").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                if let workflow {
                    Button { page = .workflow } label: {
                        Label("Продолжить · " + workflow.rawValue, systemImage: "arrow.right.circle")
                    }
                    .buttonStyle(.borderedProminent)
                }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 235), spacing: 14)], spacing: 14) {
                    ForEach(DocumentWorkflow.allCases) { item in
                        Button {
                            if item == workflow { page = .workflow }
                            else if workbench.documents.isEmpty { start(item) }
                            else { pendingWorkflow = item }
                        } label: {
                            VStack(alignment: .leading, spacing: 12) {
                                Image(systemName: item.icon).font(.title2).foregroundStyle(Color.accentColor)
                                Text(item.rawValue).font(.headline)
                                Text(item.description).foregroundStyle(.secondary)
                                Spacer(minLength: 0)
                            }
                            .padding(20)
                            .frame(maxWidth: .infinity, minHeight: 172, alignment: .topLeading)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 15))
                            .overlay { RoundedRectangle(cornerRadius: 15).strokeBorder(.quaternary) }
                            .contentShape(RoundedRectangle(cornerRadius: 15))
                        }
                        .buttonStyle(.plain)
                        .disabled(workbench.busy && item != workflow)
                    }
                }
            }
            .padding(28)
            .frame(maxWidth: 1080)
            .frame(maxWidth: .infinity)
        }
    }

    private func start(_ item: DocumentWorkflow) {
        guard !workbench.busy else { return }
        workbench.newWorkflow()
        workbench.instruction = item.task
        workflow = item
        page = .workflow
    }
}
