import PrivacyCore
import SwiftUI
import UniformTypeIdentifiers

@main
struct AIAgentPrivacyApp: App {
    @AppStorage("appearanceTheme") private var theme: AppearanceTheme = .auto

    var body: some Scene {
        Window("aiagent", id: "workspace") {
            MacHome(theme: $theme).preferredColorScheme(theme.colorScheme)
        }
        .defaultSize(width: 1160, height: 760)
        Settings {
            ConnectionsSettings().preferredColorScheme(theme.colorScheme)
        }
    }
}

struct WorkspaceView: View {
    @ObservedObject var workbench: Workbench
    let title: String
    let initialTask: String
    @AppStorage("localModelAddress") private var localAddress = OllamaConnection.defaultAddress
    @AppStorage("localModelName") private var localModel = "llama3.1:8b"
    @AppStorage("desktopWorkflowSource") private var source: DesktopModelSource = .aiagent
    private var models = DesktopModelSettings()
    @State private var fragment = ""
    @State private var showTask = false
    @State private var isDropTarget = false
    @State private var confirmingReset = false

    private let accent = Color(red: 0.38, green: 0.30, blue: 0.87)

    var body: some View {
        HStack(spacing: 0) {
            workflowRail
            Divider()
            VStack(alignment: .leading, spacing: 18) {
                stageHeading
                stageContent
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .disabled(workbench.busy)
                status
                footer
            }
            .padding(.horizontal, 30)
            .padding(.vertical, 22)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(minWidth: 855, minHeight: 620)
        .background(Color(nsColor: .windowBackgroundColor))
        .tint(accent)
        .confirmationDialog("Начать новый процесс?", isPresented: $confirmingReset) {
            Button("Начать новый процесс", role: .destructive) { resetWorkflow() }
            Button("Продолжить работу", role: .cancel) {}
        } message: {
            Text("Документы, замены и результат текущего процесса будут очищены из окна.")
        }
    }

    private var workflowRail: some View {
        VStack(alignment: .leading, spacing: 21) {
            Label("Приватный процесс", systemImage: "lock.shield")
                .font(.callout.weight(.semibold)).foregroundStyle(accent)
            Text(title)
                .font(.title2.bold()).fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Workbench.Stage.allCases, id: \.self) { step in
                    let selected = workbench.stage == step
                    let complete = workbench.completed(step)
                    Button { workbench.open(step) } label: {
                        HStack(spacing: 10) {
                            Image(systemName: step.icon).frame(width: 22)
                            Text(step.rawValue).lineLimit(1)
                            Spacer(minLength: 2)
                            if complete && !selected {
                                Image(systemName: "checkmark").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                                    .accessibilityLabel("Готово")
                            }
                        }
                        .font(.callout.weight(selected ? .semibold : .regular))
                        .padding(.horizontal, 10).padding(.vertical, 10)
                        .foregroundStyle(selected ? accent : workbench.canOpen(step) ? Color.primary : Color.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(selected ? accent.opacity(0.13) : Color.clear, in: RoundedRectangle(cornerRadius: 9))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!workbench.canOpen(step))
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
            Spacer()
            Button("Новый процесс", systemImage: "plus.circle") {
                if workbench.documents.isEmpty { resetWorkflow() } else { confirmingReset = true }
            }
            .buttonStyle(ActionButtonStyle())
            .disabled(workbench.busy)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 24)
        .frame(width: 231)
        .frame(maxHeight: .infinity, alignment: .topLeading)
        .background(.regularMaterial)
    }

    private var stageHeading: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(workbench.stage.rawValue).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            Text(stageDescription).font(.callout).foregroundStyle(.secondary)
        }
    }

    private var stageDescription: String {
        switch workbench.stage {
        case .document: "Добавьте договор, приложения или переписку для обработки в одном процессе."
        case .task: "Опишите, какой результат вы хотите получить по добавленным документам."
        case .preview: "Просмотрите обезличенные документы и задачу. Исходники и таблица замен остаются на Mac."
        case .processing: "Выбранная модель получит подготовленный текст с метками. Исходные файлы останутся на Mac."
        case .result: "Данные восстановлены на Mac. Сохраните результат отдельным документом Word."
        }
    }

    @ViewBuilder private var stageContent: some View {
        switch workbench.stage {
        case .document: documentView
        case .task: taskView
        case .preview: previewView
        case .processing: processingView
        case .result: resultView
        }
    }

    private var documentView: some View {
        VStack(alignment: .leading, spacing: 14) {
            dropZone
            if !workbench.documents.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        ForEach(workbench.documents) { document in
                            HStack(spacing: 6) {
                                Button { workbench.selectedDocument = document.id } label: {
                                    Label(document.name, systemImage: "doc.text").lineLimit(1)
                                }
                                .help(document.name)
                                .accessibilityAddTraits(workbench.selectedDocument == document.id ? .isSelected : [])
                                Button { workbench.removeDocument(document.id) } label: {
                                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                                }
                                .accessibilityLabel("Убрать \(document.name)")
                            }
                            .buttonStyle(.plain)
                            .padding(8)
                            .background(workbench.selectedDocument == document.id ? accent.opacity(0.12) : Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                }
                .scrollIndicators(.hidden)
                if let document = workbench.currentDocument {
                    editor(Binding(get: { workbench.currentText }, set: { workbench.currentText = $0 }), label: document.name)
                        .id(document.id)
                }
            }
        }
    }

    private var dropZone: some View {
        VStack(spacing: workbench.documents.isEmpty ? 12 : 7) {
            Image(systemName: "tray.and.arrow.down.fill")
                .font(.system(size: workbench.documents.isEmpty ? 43 : 24, weight: .medium))
                .foregroundStyle(accent).accessibilityHidden(true)
            Text(workbench.documents.isEmpty ? "Перетащите файлы сюда" : "Перетащите ещё файлы")
                .font(workbench.documents.isEmpty ? .title2.bold() : .headline)
            Text("DOCX, PDF и текстовые файлы")
                .font(.caption).foregroundStyle(.secondary)
            HStack(spacing: 12) {
                Button("Выбрать файлы…", systemImage: "folder") { workbench.openDocuments() }
                    .buttonStyle(ActionButtonStyle(.primary))
                    .keyboardShortcut("o")
                Button("Вставить текст", systemImage: "clipboard") { workbench.addTextDocument() }
                    .buttonStyle(ActionButtonStyle())
            }
        }
        .padding(workbench.documents.isEmpty ? 30 : 14)
        .frame(maxWidth: .infinity, maxHeight: workbench.documents.isEmpty ? .infinity : nil)
        .background(accent.opacity(isDropTarget ? 0.15 : 0.045), in: RoundedRectangle(cornerRadius: 16))
        .overlay {
            RoundedRectangle(cornerRadius: 16)
                .strokeBorder(accent.opacity(isDropTarget ? 1 : 0.38), style: StrokeStyle(lineWidth: isDropTarget ? 2 : 1, dash: [6, 5]))
                .allowsHitTesting(false)
        }
        .onDrop(of: [.fileURL], isTargeted: $isDropTarget, perform: receiveFiles)
    }

    private func receiveFiles(_ providers: [NSItemProvider]) -> Bool {
        guard !providers.isEmpty && !workbench.busy else { return false }
        return receiveDocumentDrop(providers, onReceive: workbench.load, onError: workbench.showError)
    }

    private var taskView: some View {
        VStack(alignment: .leading, spacing: 13) {
            Label("Документов: \(workbench.documents.count)", systemImage: "doc.on.doc")
                .font(.callout).foregroundStyle(.secondary)
            editor($workbench.instruction, label: "Задача для модели")
            HStack(spacing: 9) {
                Button("Проверить договор") {
                    workbench.instruction = "Проверь договор и связанные документы. Перечисли риски, спорные условия и вопросы для уточнения."
                }
                Button("Составить сводку") {
                    workbench.instruction = "Подготовь краткую сводку документов. Выдели главные факты, сроки и обязательства."
                }
            }
            .buttonStyle(ActionButtonStyle())
            .controlSize(.small)
        }
    }

    @ViewBuilder private var previewView: some View {
        if let draft = workbench.draft {
            VStack(alignment: .leading, spacing: 12) {
                Picker("Область просмотра", selection: $showTask) {
                    Text("Документы").tag(false)
                    Text("Задача").tag(true)
                }
                .labelsHidden().pickerStyle(.segmented).frame(maxWidth: 280, alignment: .leading)
                if draft.counts.isEmpty {
                    Text("Ollama не нашла фрагментов для замены. Проверьте текст перед отправкой.")
                        .font(.callout).foregroundStyle(.secondary)
                } else {
                    Text(draft.counts.sorted { $0.key.label < $1.key.label }.map { "\($0.key.label) · \($0.value)" }.joined(separator: "   "))
                        .foregroundStyle(.secondary).font(.caption)
                }
                if draft.unmatchedSuggestions > 0 {
                    Label("Предложения Ollama без совпадения в исходнике: \(draft.unmatchedSuggestions). Проверьте задачу и документы вручную.",
                          systemImage: "exclamationmark.triangle")
                        .font(.callout)
                        .foregroundStyle(.orange)
                }
                textPanel(showTask ? draft.maskedTask : draft.maskedDocument)
                HStack {
                    TextField("Фрагмент для ручной замены", text: $fragment)
                        .textFieldStyle(.roundedBorder)
                    Button("Заменить", systemImage: "text.badge.checkmark") {
                        if workbench.conceal(fragment) { fragment = "" }
                    }
                    .buttonStyle(ActionButtonStyle())
                    .disabled(fragment.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        } else {
            stageCard(icon: "lock.shield", title: workbench.busy ? "Локальная проверка" : "Подготовка замен",
                      description: workbench.busy ? "Ollama ищет сведения, которые нужно скрыть." : "Подготовьте текст, чтобы увидеть его перед отправкой.")
        }
    }

    private var processingView: some View {
        VStack(spacing: 12) {
            ModelSourcePicker(source: $source)
            stageCard(icon: "paperplane", title: source.title, description: models.label(source))
        }
    }

    private var resultView: some View { textPanel(workbench.answer) }

    private func stageCard(icon: String, title: String, description: String) -> some View {
        VStack(spacing: 11) {
            Image(systemName: icon).foregroundStyle(accent).font(.system(size: 38)).accessibilityHidden(true)
            Text(title).font(.title2.bold())
            Text(description).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(accent.opacity(0.045), in: RoundedRectangle(cornerRadius: 16))
    }

    private func editor(_ value: Binding<String>, label: String) -> some View {
        TextEditor(text: value).scrollContentBackground(.hidden).padding(10)
            .accessibilityLabel(label)
            .background(.background, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.secondary.opacity(0.20)).allowsHitTesting(false))
    }

    private func textPanel(_ text: String) -> some View {
        ScrollView {
            Text(text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(14)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.background, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.secondary.opacity(0.20)).allowsHitTesting(false))
    }

    @ViewBuilder private var status: some View {
        if workbench.busy {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(workbench.working).font(.callout)
                Spacer()
                Button("Остановить", systemImage: "stop.fill") { workbench.stop() }
                    .buttonStyle(ActionButtonStyle(.stop))
            }
        } else if let error = workbench.error {
            HStack(alignment: .firstTextBaseline) {
                Label(error, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.red).textSelection(.enabled)
                if workbench.stage == .preview || workbench.stage == .processing {
                    Spacer()
                    SettingsLink { Label("Настройки", systemImage: "gearshape") }
                        .buttonStyle(ActionButtonStyle())
                        .controlSize(.small)
                }
            }
        } else if (workbench.stage == .document || workbench.stage == .task) && workbench.exceedsPreparationLimit {
            Label("Общий объём превышает 100 000 знаков. Сократите текст или вынесите часть файлов в другой процесс.",
                  systemImage: "doc.badge.ellipsis")
                .font(.callout).foregroundStyle(.secondary)
        } else if !workbench.notice.isEmpty {
            Label(workbench.notice, systemImage: "info.circle").font(.callout).foregroundStyle(.secondary)
        }
    }

    private var footer: some View {
        HStack {
            switch workbench.stage {
            case .document: EmptyView()
            case .task: back(to: .document)
            case .preview: back(to: .task)
            case .processing: back(to: .preview)
            case .result: back(to: .preview)
            }
            Spacer()
            switch workbench.stage {
            case .document:
                Button("Далее", systemImage: "arrow.right") { workbench.open(.task) }
                    .buttonStyle(ActionButtonStyle(.primary))
                    .disabled(!workbench.hasText || workbench.exceedsPreparationLimit)
            case .task:
                Button("Подготовить замены", systemImage: "lock.shield") { prepare() }
                    .buttonStyle(ActionButtonStyle(.primary))
                    .disabled(workbench.instruction.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            case .preview:
                if workbench.draft == nil {
                    Button("Подготовить замены", systemImage: "lock.shield", action: prepare)
                        .buttonStyle(ActionButtonStyle(.primary))
                } else {
                    Button("К обработке", systemImage: "arrow.right") { workbench.continueAfterReview() }
                        .buttonStyle(ActionButtonStyle(.primary))
                }
            case .processing:
                Button("Обработать документ", systemImage: "paperplane") {
                    do { workbench.send(target: try models.target(source)) }
                    catch { workbench.showError(error.localizedDescription) }
                }
                    .buttonStyle(ActionButtonStyle(.primary))
            case .result:
                Button("Скопировать", systemImage: "doc.on.doc") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(workbench.answer, forType: .string)
                }
                .buttonStyle(ActionButtonStyle())
                Button("Сохранить Word…", systemImage: "arrow.down.doc") { workbench.saveWord() }
                    .buttonStyle(ActionButtonStyle(.primary))
            }
        }
        .controlSize(.large)
        .disabled(workbench.busy)
    }

    private func back(to stage: Workbench.Stage) -> some View {
        Button("Назад", systemImage: "arrow.left") { workbench.open(stage) }
            .buttonStyle(ActionButtonStyle())
    }

    private func prepare() {
        fragment = ""
        showTask = false
        workbench.prepare(address: localAddress, model: localModel)
    }

    private func resetWorkflow() {
        fragment = ""
        showTask = false
        workbench.newWorkflow()
        workbench.instruction = initialTask
    }
}
