const vscode = require('vscode');
const {CODE_LIMIT, PROJECT_FILE_LIMIT} = require('./client');

async function chooseProject(uri, selection, draft) {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) throw new Error('Откройте папку проекта в VS Code.');
    const selected = new Map((selection?.length ? selection : uri ? [uri] : [])
        .map(file => [file.toString(), file]));
    const pick = () => vscode.window.showOpenDialog({
        defaultUri: vscode.window.activeTextEditor
            ? vscode.workspace.getWorkspaceFolder(vscode.window.activeTextEditor.document.uri)?.uri || folders[0].uri
            : folders[0].uri,
        canSelectFiles: true,
        canSelectFolders: false,
        canSelectMany: true,
        openLabel: 'Добавить файлы проекта',
    });
    while (true) {
        if (!selected.size) {
            const files = await pick();
            if (!files?.length) return;
            files.forEach(file => selected.set(file.toString(), file));
        }
        if (selected.size > PROJECT_FILE_LIMIT) throw new Error('Выберите до 12 файлов за один запрос.');
        const detail = [...selected.values()].map(file => vscode.workspace.asRelativePath(file)).join(', ');
        const actions = draft ? [{label: 'Подготовить черновик', mode: 'project_review', detail}] : [
            {label: 'Предложить правки', mode: 'project_edit', detail},
            {label: 'Попросить ревью', mode: 'project_review', detail},
        ];
        actions.push({label: 'Добавить файлы из другой папки…'});
        const action = await vscode.window.showQuickPick(actions, {
            title: 'aiagent · Выбрано файлов: ' + selected.size, placeHolder: 'Выберите действие для набора файлов',
        });
        if (!action) return;
        if (action.mode) return {mode: action.mode, uris: [...selected.values()]};
        const files = await pick();
        files?.forEach(file => selected.set(file.toString(), file));
    }
}

async function readProject(uris) {
    const files = await Promise.all(uris.map(async (uri, index) => {
        if (!vscode.workspace.getWorkspaceFolder(uri) || uri.scheme === 'aiagent') {
            throw new Error('Выбирайте файлы из открытого проекта.');
        }
        const path = vscode.workspace.asRelativePath(uri);
        const stat = await vscode.workspace.fs.stat(uri);
        if (!(stat.type & vscode.FileType.File)) throw new Error('Выберите текстовый файл: ' + path);
        const document = await vscode.workspace.openTextDocument(uri);
        const code = document.getText();
        if (code.includes('\0')) throw new Error('Выберите текстовый файл: ' + path);
        return {
            uri, document, version: document.version,
            eol: document.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n',
            input: {id: 'f' + (index + 1), path, language: document.languageId, code},
        };
    }));
    if (files.reduce((length, file) => length + file.input.code.length, 0) > CODE_LIMIT) {
        throw new Error('Выберите файлы суммарно до 60 000 символов.');
    }
    return files;
}

async function currentDocuments(files, nextStep = 'Запустите запрос заново.') {
    const current = await Promise.all(files.map(async file => {
        try {
            const stat = await vscode.workspace.fs.stat(file.uri);
            return stat.type & vscode.FileType.File ? await vscode.workspace.openTextDocument(file.uri) : null;
        } catch {
            return null;
        }
    }));
    for (const [index, document] of current.entries()) {
        const file = files[index];
        if (!document || document.isClosed || document.getText() !== file.input.code
                || (document === file.document && document.version !== file.version)) {
            throw new Error('Файл «' + file.input.path + '» изменился или недоступен. ' + nextStep);
        }
    }
    return new Map(current.map((document, index) => [files[index].input.id, document]));
}

module.exports = {chooseProject, currentDocuments, readProject};
