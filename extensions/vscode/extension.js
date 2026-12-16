const vscode = require('vscode');
const {randomUUID} = require('node:crypto');
const {posix: path} = require('node:path');
const {CODE_LIMIT, createClient, matchesSnapshot, parseProjectProposal, parseProposal,
    replacementText, serverOrigin} = require('./client');
const {chooseProject, currentDocuments, readProject} = require('./project');

const SECRET = 'aiagent.connection';
const DEFAULT_SERVER = 'https://ai.kislovs.ru';

function activate(context) {
    const previews = new Map();
    const window = vscode.window;
    let active = false;
    let proposal;

    async function setProposal(value) {
        const previous = proposal;
        proposal = value;
        if (previous?.kind === 'project' && previous !== value) {
            const open = new Set(vscode.workspace.textDocuments.map(doc => doc.uri.toString()));
            for (const [, before, after] of previous.resources) {
                for (const uri of [before, after]) {
                    if (!open.has(uri.toString())) previews.delete(uri.toString());
                }
            }
        }
        await Promise.all([
            vscode.commands.executeCommand('setContext', 'aiagent.hasProposal', value?.kind === 'single'),
            vscode.commands.executeCommand('setContext', 'aiagent.hasProjectProposal', value?.kind === 'project'),
        ]);
    }

    function preview(name, text) {
        const uri = vscode.Uri.from({scheme: 'aiagent', path: '/' + randomUUID() + '/' + name});
        previews.set(uri.toString(), text);
        return uri;
    }

    async function showAnswer(text) {
        const uri = preview('Ответ aiagent.md', text);
        const doc = await vscode.workspace.openTextDocument(uri);
        await window.showTextDocument(doc, {viewColumn: vscode.ViewColumn.Beside, preview: false});
    }

    async function getConnection() {
        const stored = await context.secrets.get(SECRET);
        return stored ? JSON.parse(stored) : undefined;
    }

    async function connect() {
        const previous = await getConnection();
        const input = await window.showInputBox({
            title: 'aiagent · Подключение',
            prompt: 'Адрес вашего сервера aiagent',
            value: previous?.origin || DEFAULT_SERVER,
            validateInput(value) {
                try { serverOrigin(value); } catch { return 'Введите адрес вида https://ai.kislovs.ru.'; }
            },
        });
        if (input === undefined) return;
        const origin = serverOrigin(input);
        const token = await window.showInputBox({
            title: 'aiagent · Токен VS Code',
            prompt: 'В aiagent откройте «Профиль → Токены API и MCP → Создать токен для VS Code» и вставьте токен',
            password: true,
            ignoreFocusOut: true,
            validateInput: value => /^aia_[A-Za-z0-9_-]{43}$/.test(value.trim()) ? undefined : 'Вставьте токен из профиля aiagent.',
        });
        if (token === undefined) return;
        const connection = {origin, token: token.trim()};
        await window.withProgress({location: vscode.ProgressLocation.Notification, title: 'aiagent · Проверяю подключение'},
            () => createClient(connection).agents());
        await context.secrets.store(SECRET, JSON.stringify(connection));
        await setProposal(undefined);
        void window.showInformationMessage('aiagent подключён. Токен сохранён в хранилище VS Code.');
        return connection;
    }

    async function applyProposal(expected = proposal) {
        if (expected?.kind !== 'single' || expected !== proposal) return;
        const {editor, snapshot, replacement, range, name} = expected;
        const verify = () => proposal === expected && matchesSnapshot(editor.document, snapshot);
        if (!verify()) {
            await setProposal(undefined);
            throw new Error('Файл изменился после отправки. Запросите правку заново.');
        }
        const approved = await window.showWarningMessage('Применить предложенную правку к «' + name + '»?',
            {modal: true, detail: 'Правка появится в редакторе. Сохраните файл, когда будете готовы.'}, 'Применить');
        if (!approved) return;
        const target = verify() && await window.showTextDocument(editor.document, {viewColumn: editor.viewColumn});
        if (!target || !verify() || !(await target.edit(builder => builder.replace(range, replacement)))) {
            await setProposal(undefined);
            throw new Error('Файл изменился или недоступен. Запросите правку заново.');
        }
        await setProposal(undefined);
        void window.showInformationMessage('Правка внесена в редактор. Её можно отменить обычной командой «Отменить».');
    }

    async function confirmDraft(origin, agent, task, scope) {
        const files = task.files
            ? task.files.map(file => file.path + ' · ' + file.code.length + ' симв.').join('\n')
            : scope + ' · ' + task.code.length + ' симв.';
        const detail = [
            'Сервер ' + origin + ' сохранит задачу и код до первого открытия, максимум на 10 минут. '
                + 'Модель получит запрос только после отправки в браузере.',
            agent + ' · ' + task.instruction,
            files,
        ].join('\n\n');
        const action = 'Передать и открыть';
        const choice = await window.showWarningMessage('Открыть черновик в браузере?', {modal: true, detail}, action);
        return choice === action;
    }

    async function requestCode(payload, scope, beforeSend, draft) {
        const editing = payload.mode.endsWith('edit');
        const connection = (await getConnection()) || (await connect());
        if (!connection) return;
        const client = createClient(connection);
        const agents = await window.withProgress({location: vscode.ProgressLocation.Notification, title: 'aiagent · Загружаю агентов'},
            () => client.agents());
        if (!agents.length) throw new Error('В aiagent нужна доступная модель для работы с кодом.');
        const items = agents.map(agent => ({label: agent.name.replaceAll('_', ' '), description: agent.model, id: agent.id}));
        items.sort((a, b) => Number(b.id === 'software_developer') - Number(a.id === 'software_developer'));
        const selected = await window.showQuickPick(items, {placeHolder: 'Выберите агента для работы с кодом'});
        if (!selected) return;
        const instruction = await window.showInputBox({
            title: draft ? 'aiagent · Задача для черновика' : editing ? 'aiagent · Что изменить?' : 'aiagent · Что проверить?',
            prompt: (draft ? '' : 'Отправить · ') + scope + ' · сервер ' + connection.origin,
            value: draft || editing ? undefined : 'Найди ошибки и предложи проверки.',
            validateInput: value => !value.trim() || value.length > 4_000 ? 'Опишите задачу, до 4000 символов.' : undefined,
        });
        if (!instruction) return;
        const task = {...payload, agent: selected.id, instruction: instruction.trim()};
        if (draft && !await confirmDraft(connection.origin, selected.label, task, scope)) return;
        await beforeSend();
        if (draft) {
            const url = await window.withProgress({
                location: vscode.ProgressLocation.Notification, title: 'aiagent · Создаю черновик',
            }, () => client.createDraft(task));
            if (!await vscode.env.openExternal(vscode.Uri.parse(url))) {
                throw new Error('Черновик создан, но браузер не открылся. Проверьте браузер по умолчанию.');
            }
            return;
        }
        return window.withProgress({
            location: vscode.ProgressLocation.Notification, title: 'aiagent · ' + selected.label, cancellable: true,
        }, async (progress, cancellation) => {
            const controller = new AbortController();
            if (cancellation.isCancellationRequested) controller.abort();
            const subscription = cancellation.onCancellationRequested(() => controller.abort());
            try {
                progress.report({message: 'Ожидаю ответ модели…'});
                const result = await client.run(task, controller.signal, message => progress.report({message}));
                return cancellation.isCancellationRequested ? undefined : result;
            } catch (error) {
                if (!controller.signal.aborted) throw error;
            } finally {
                subscription.dispose();
            }
        });
    }

    async function run(mode, draft = false) {
        if (!vscode.workspace.isTrusted) throw new Error('Откройте доверенное рабочее пространство.');
        const editor = window.activeTextEditor;
        if (!editor || editor.document.uri.scheme === 'aiagent') throw new Error('Откройте файл с кодом.');
        if (editor.selections.length !== 1) throw new Error('Для запроса оставьте одно выделение.');
        const doc = editor.document;
        const snapshot = {uri: doc.uri.toString(), version: doc.version, text: doc.getText()};
        const wholeFile = editor.selection.isEmpty;
        const range = wholeFile
            ? new vscode.Range(new vscode.Position(0, 0), doc.positionAt(snapshot.text.length))
            : editor.selection;
        const start = doc.offsetAt(range.start);
        const end = doc.offsetAt(range.end);
        const code = snapshot.text.slice(start, end);
        const name = path.basename(doc.uri.path) || 'Фрагмент';
        const eol = doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n';
        if (!code.trim()) throw new Error('В файле или выделении нет кода.');
        if (draft && code.includes('\0')) throw new Error('Выберите текстовый фрагмент кода.');
        if (code.length > CODE_LIMIT) throw new Error('Выделите фрагмент до 60 000 символов.');

        const scope = wholeFile ? 'Файл целиком · ' + name : 'Выделение из ' + name + ' со строки ' + (range.start.line + 1);
        const answer = await requestCode({mode, filename: name, language: doc.languageId, code, start_line: range.start.line + 1},
            scope, () => {
                if (!matchesSnapshot(doc, snapshot)) throw new Error('Файл изменился. Запустите запрос заново.');
            }, draft);
        if (answer === undefined) return;
        if (mode === 'review') return showAnswer(answer);

        const result = parseProposal(answer);
        if (!result) {
            void window.showWarningMessage('Ответ не содержит правку в формате VS Code. Открыл ответ агента.');
            return showAnswer(answer);
        }
        const replacement = result.replacement === null ? code : replacementText(result.replacement, eol);
        if (replacement === code) return showAnswer(result.summary || 'Агент не предложил изменений.');
        if (!matchesSnapshot(doc, snapshot)) {
            void window.showWarningMessage('Файл изменился. Запросите правку заново, чтобы увидеть сравнение.');
            return showAnswer(result.summary + '\n\n' + replacement);
        }

        const proposed = preview(name, snapshot.text.slice(0, start) + replacement + snapshot.text.slice(end));
        try {
            await vscode.commands.executeCommand('vscode.diff', doc.uri, proposed, 'aiagent · Правка для ' + name,
                {viewColumn: vscode.ViewColumn.Beside});
        } catch (error) {
            previews.delete(proposed.toString());
            throw error;
        }
        const offer = {kind: 'single', editor, snapshot, range, replacement, name, proposed};
        await setProposal(offer);
        if (result.summary) {
            const summary = preview('Описание правки.md', result.summary);
            void window.showInformationMessage('Правка готова к проверке.', 'Применить…', 'Пояснение').then(choice => {
                if (choice === 'Применить…' && proposal === offer) {
                    void vscode.commands.executeCommand('aiagent.apply', offer.proposed);
                }
                if (choice === 'Пояснение') {
                    void vscode.workspace.openTextDocument(summary)
                        .then(doc => window.showTextDocument(doc, {viewColumn: vscode.ViewColumn.Beside}))
                        .catch(showError);
                } else {
                    previews.delete(summary.toString());
                }
            });
        } else {
            void window.showInformationMessage('Правка готова. Для применения используйте команду «aiagent: Применить предложенную правку».');
        }
    }

    function openProjectPreview(offer) {
        return vscode.commands.executeCommand('vscode.changes', 'aiagent · Набор правок (' + offer.changes.length + ')',
            offer.resources);
    }

    async function runProject(uri, selection, draft = false) {
        if (!vscode.workspace.isTrusted) throw new Error('Откройте доверенное рабочее пространство.');
        const target = await chooseProject(uri, selection, draft);
        if (!target) return;
        const files = await readProject(target.uris);
        const answer = await requestCode({mode: target.mode, files: files.map(file => file.input)},
            'Выбранные файлы (' + files.length + ')', () => currentDocuments(files), draft);
        if (answer === undefined) return;
        if (target.mode === 'project_review') return showAnswer(answer);

        const result = parseProjectProposal(answer, files.map(file => file.input.id));
        if (!result) {
            void window.showWarningMessage('Ответ не содержит корректный набор правок. Открыл ответ агента.');
            return showAnswer(answer);
        }
        const replacements = new Map(result.changes.map(change => [change.id, change.replacement]));
        const changes = [];
        for (const file of files) {
            if (!replacements.has(file.input.id)) continue;
            const replacement = replacementText(replacements.get(file.input.id), file.eol);
            if (replacement !== file.input.code) changes.push({file, replacement});
        }
        if (!changes.length) return showAnswer(result.summary || 'Агент не предложил изменений.');
        const resources = changes.map(({file, replacement}) => [
            file.uri, preview(file.input.path, file.input.code), preview(file.input.path, replacement),
        ]);
        const offer = {kind: 'project', changes, resources};
        try {
            await openProjectPreview(offer);
        } catch (error) {
            for (const [, before, after] of resources) {
                previews.delete(before.toString());
                previews.delete(after.toString());
            }
            throw error;
        }
        await setProposal(offer);
        void window.showInformationMessage('Открыто сравнение. После просмотра выберите файлы для применения.',
            'Выбрать файлы…', ...(result.summary ? ['Пояснение'] : [])).then(choice => {
            if (choice === 'Выбрать файлы…' && proposal === offer) void vscode.commands.executeCommand('aiagent.applyProject');
            if (choice === 'Пояснение') void showAnswer(result.summary).catch(showError);
        });
    }

    async function applyProject() {
        const offer = proposal;
        if (offer?.kind !== 'project') return;
        const selected = await window.showQuickPick(offer.changes.map(change => ({
            label: change.file.input.path, picked: true, change,
        })), {
            title: 'aiagent · Какие правки применить?',
            placeHolder: 'Оставьте галочки у нужных файлов и нажмите Enter',
            canPickMany: true,
        });
        if (!selected?.length) return;

        const action = 'Применить выбранные';
        const choice = await window.showWarningMessage('Применить правки к выбранным файлам (' + selected.length + ')?',
            {modal: true, detail: selected.map(item => item.label).join('\n')}, action);
        if (choice !== action) return;

        const selectedFiles = selected.map(({change}) => change.file);
        const documents = await currentDocuments(selectedFiles, 'Снимите с него галочку или запросите новые правки.');
        const edit = new vscode.WorkspaceEdit();
        for (const {change: {file, replacement}} of selected) {
            const doc = documents.get(file.input.id);
            edit.replace(doc.uri, new vscode.Range(new vscode.Position(0, 0),
                doc.positionAt(file.input.code.length)), replacement);
        }
        if (!await vscode.workspace.applyEdit(edit)) {
            throw new Error('VS Code отклонил правки. Проверьте состояние выбранных файлов.');
        }
        await setProposal(undefined);
        void window.showInformationMessage('Правки применены к выбранным файлам. Проверьте и сохраните изменения.');
    }

    function showError(error) {
        void window.showErrorMessage('aiagent · ' + error.message);
    }

    const commands = {
        connect,
        disconnect: async () => {
            await context.secrets.delete(SECRET);
            await setProposal(undefined);
            void window.showInformationMessage('Токен удалён из VS Code. Отозвать его можно в профиле aiagent.');
        },
        review: () => run('review'),
        edit: () => run('edit'),
        openDraft: () => run('review', true),
        project: (uri, selection) => runProject(uri, selection),
        openProjectDraft: (uri, selection) => runProject(uri, selection, true),
        projectPreview: () => proposal?.kind === 'project' && openProjectPreview(proposal),
        applyProject,
        apply: uri => {
            if (uri?.scheme === 'aiagent' && uri.toString() !== proposal?.proposed?.toString()) {
                throw new Error('В этом окне показана более ранняя правка.');
            }
            return applyProposal();
        },
    };
    for (const [command, action] of Object.entries(commands)) {
        context.subscriptions.push(vscode.commands.registerCommand('aiagent.' + command, async (...args) => {
            if (active) return void window.showInformationMessage('Дождитесь завершения текущего действия aiagent.');
            active = true;
            try { await action(...args); } catch (error) { showError(error); } finally { active = false; }
        }));
    }
    context.subscriptions.push(
        vscode.workspace.registerTextDocumentContentProvider('aiagent', {
            provideTextDocumentContent: uri => previews.get(uri.toString()) || '',
        }),
        vscode.workspace.onDidCloseTextDocument(doc => {
            if (doc.uri.scheme !== 'aiagent') return;
            if (proposal?.kind === 'project' && proposal.resources.some(([, before, after]) =>
                doc.uri.toString() === before.toString() || doc.uri.toString() === after.toString())) return;
            previews.delete(doc.uri.toString());
            if (proposal?.proposed?.toString() === doc.uri.toString()) void setProposal(undefined);
        }),
    );
}

module.exports = {activate};
