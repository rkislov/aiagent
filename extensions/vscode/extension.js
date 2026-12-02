const vscode = require('vscode');
const {randomUUID} = require('node:crypto');
const {posix: path} = require('node:path');
const {CODE_LIMIT, createClient, matchesSnapshot, parseProposal, replacementText, serverOrigin} = require('./client');

const SECRET = 'aiagent.connection';
const DEFAULT_SERVER = 'https://ai.kislovs.ru';

function activate(context) {
    const previews = new Map();
    const window = vscode.window;
    let active = false;
    let proposal;

    async function setProposal(value) {
        proposal = value;
        await vscode.commands.executeCommand('setContext', 'aiagent.hasProposal', Boolean(value));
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
        if (!expected || expected !== proposal) return;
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

    async function run(mode) {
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
        const language = doc.languageId;
        const eol = doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n';
        if (!code.trim()) throw new Error('В файле или выделении нет кода.');
        if (code.length > CODE_LIMIT) throw new Error('Выделите фрагмент до 60 000 символов.');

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
            title: mode === 'edit' ? 'aiagent · Что изменить?' : 'aiagent · Что проверить?',
            prompt: (wholeFile ? 'Весь файл ' : 'Выделение в файле ') + name + ' будет отправлено на ' + connection.origin,
            value: mode === 'edit' ? undefined : 'Найди ошибки и предложи проверки.',
            validateInput: value => !value.trim() || value.length > 4_000 ? 'Опишите задачу, до 4000 символов.' : undefined,
        });
        if (!instruction) return;
        if (!matchesSnapshot(doc, snapshot)) throw new Error('Файл изменился. Запустите запрос заново.');

        const answer = await window.withProgress({
            location: vscode.ProgressLocation.Notification, title: 'aiagent · ' + selected.label, cancellable: true,
        }, async (progress, cancellation) => {
            const controller = new AbortController();
            if (cancellation.isCancellationRequested) controller.abort();
            const subscription = cancellation.onCancellationRequested(() => controller.abort());
            try {
                progress.report({message: 'Ожидаю ответ модели…'});
                const result = await client.run({agent: selected.id, mode, instruction: instruction.trim(),
                    filename: name, language, code, start_line: range.start.line + 1}, controller.signal,
                message => progress.report({message}));
                return cancellation.isCancellationRequested ? undefined : result;
            } catch (error) {
                if (!controller.signal.aborted) throw error;
            } finally {
                subscription.dispose();
            }
        });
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
        const offer = {editor, snapshot, range, replacement, name, proposed};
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
        apply: uri => {
            if (uri?.scheme === 'aiagent' && uri.toString() !== proposal?.proposed.toString()) {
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
            previews.delete(doc.uri.toString());
            if (proposal?.proposed.toString() === doc.uri.toString()) void setProposal(undefined);
        }),
    );
}

module.exports = {activate};
