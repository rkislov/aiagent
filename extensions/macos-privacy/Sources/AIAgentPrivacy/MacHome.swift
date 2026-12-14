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
    private enum Page { case chat, catalog, workflow }

    @Binding var theme: AppearanceTheme
    @StateObject private var workbench = Workbench()
    @StateObject private var chat = MacChat()
    @State private var page: Page = .chat
    @State private var workflow: DocumentWorkflow?
    @State private var pendingWorkflow: DocumentWorkflow?
    @State private var dropping = false
    @State private var resetChat = false
    @AppStorage("sidebarVisible") private var sidebarVisible = true
    @AppStorage("chatHistoryExpanded") private var historyExpanded = true

    var body: some View {
        HStack(spacing: 0) {
            if sidebarVisible {
                sidebar
                    .frame(width: 235)
                    .transition(.move(edge: .leading).combined(with: .opacity))
            }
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
        .frame(minWidth: sidebarVisible && page == .workflow ? 1040 : 780, minHeight: 620)
        .background {
            ZStack(alignment: .topTrailing) {
                Color(nsColor: .windowBackgroundColor)
                RadialGradient(colors: [Color.accentColor.opacity(0.10), .clear],
                               center: .topTrailing, startRadius: 0, endRadius: 530)
            }
            .ignoresSafeArea()
        }
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button {
                    withAnimation(.easeInOut(duration: 0.18)) { sidebarVisible.toggle() }
                } label: {
                    Label(sidebarVisible ? "Свернуть панель" : "Показать панель", systemImage: "sidebar.left")
                }
                .help(sidebarVisible ? "Свернуть панель" : "Показать панель")
            }
            ToolbarItem(placement: .primaryAction) {
                HStack(spacing: 12) {
                    if !sidebarVisible {
                        Button { requestNewChat() } label: { Label("Новый диалог", systemImage: "square.and.pencil") }
                            .disabled(chat.busy)
                        Button { page = .catalog } label: { Label("Процессы", systemImage: "square.stack") }
                    }
                    AppearanceThemePicker(theme: $theme)
                    SettingsLink { Label("Настройки", systemImage: "gearshape") }
                        .help("Настройки приложения (⌘,)")
                }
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
        .confirmationDialog("Начать новый диалог?", isPresented: $resetChat) {
            Button("Начать диалог") { chat.newChat(); page = .chat }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("Набранное сообщение в текущем новом диалоге будет очищено.")
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 15) {
            HStack(spacing: 9) {
                Image(systemName: "bolt.fill")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 28, height: 28)
                    .background(Color.accentColor.opacity(0.13), in: RoundedRectangle(cornerRadius: 8))
                Text("aiagent").font(.title3.bold())
            }
            .padding(.horizontal, 7)
            VStack(spacing: 4) {
                sidebarRow("Новый диалог", icon: "square.and.pencil", active: page == .chat && chat.selected == nil) {
                    requestNewChat()
                }
                .disabled(chat.busy)
                .keyboardShortcut("n", modifiers: [.command, .shift])
                sidebarRow("Процессы", icon: "square.stack", active: page == .catalog) { page = .catalog }
                if let workflow {
                    sidebarRow(workflow.rawValue, icon: workflow.icon, active: page == .workflow) { page = .workflow }
                }
            }
            Divider()
            DisclosureGroup(isExpanded: $historyExpanded) {
                if chat.conversations.isEmpty {
                    Text("Здесь появятся диалоги.")
                        .font(.caption).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 8)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 3) {
                            ForEach(chat.conversations) { current in
                                sidebarRow(current.title, icon: "bubble.left", active: page == .chat && chat.selected == current.id) {
                                    chat.openChat(current.id)
                                    page = .chat
                                }
                                .help(current.title)
                                .disabled(chat.busy && chat.selected != current.id)
                            }
                        }
                        .padding(.top, 5)
                    }
                }
            } label: {
                Text("Диалоги").font(.callout.weight(.semibold))
            }
            Spacer(minLength: 0)
            SettingsLink { Label("Настройки", systemImage: "gearshape") }
                .buttonStyle(SidebarRowStyle(active: false))
        }
        .padding(13)
        .floatingSurface(corner: 19, shadow: 13)
        .padding(.leading, 12).padding(.vertical, 12).padding(.trailing, 6)
    }

    private func sidebarRow(_ title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: icon).frame(width: 17)
                Text(title).lineLimit(1)
            }
        }
        .buttonStyle(SidebarRowStyle(active: active))
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func requestNewChat() {
        guard !chat.busy else { return }
        if chat.selected == nil && !chat.input.isEmpty { resetChat = true }
        else { chat.newChat(); page = .chat }
    }

    private var catalog: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Процессы").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                if let workflow {
                    Button { page = .workflow } label: {
                        Label("Продолжить · " + workflow.rawValue, systemImage: "arrow.right.circle")
                    }
                    .buttonStyle(ActionButtonStyle(.primary))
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
                            .floatingSurface(corner: 16, shadow: 10)
                            .contentShape(RoundedRectangle(cornerRadius: 15))
                        }
                        .buttonStyle(WorkflowCardStyle())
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
