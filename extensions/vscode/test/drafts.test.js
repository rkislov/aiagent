const assert = require('node:assert/strict');
const Module = require('node:module');
const {test, mock} = require('node:test');

// Supply the editor API only while loading the two extension modules.
const vscode = {};
const load = Module._load;
const stub = mock.method(Module, '_load', function (id, ...args) {
    return id === 'vscode' ? vscode : load.call(this, id, ...args);
});
const {activate} = require('../extension');
stub.mock.restore();

const origin = 'https://ai.example.org';
const id = 'ab'.repeat(16);
const instruction = 'Объясни результат';
const documents = ['a.js', 'lib/b.js'].map((path, index) => ({
    uri: {path: '/private/' + path, scheme: 'file', toString: () => 'file:///private/' + path},
    version: 1, languageId: 'javascript',
    getText: () => index ? 'second()' : 'first()\nanswer()',
    offsetAt: position => position.offset,
    positionAt: offset => ({offset}),
}));

function editor(t, {approve = true, wholeFile = false, changeFile = false} = {}) {
    const commands = {};
    const events = [];
    const errors = [];
    const posts = [];
    const selection = {isEmpty: wholeFile, start: {line: 1, offset: 8}, end: {offset: 16}};
    const doc = {...documents[0]};
    const window = {
        activeTextEditor: {document: doc, selection, selections: [selection]},
        withProgress: (_, run) => run(),
        showQuickPick: items => items.find(item => item.id === 'helper') || items[0],
        showInputBox: () => instruction,
        showWarningMessage(_, options, action) {
            events.push('confirm');
            window.confirmation = options;
            if (changeFile) doc.version++;
            if (approve) return action;
        },
        showErrorMessage: message => errors.push(message),
    };
    Object.assign(vscode, {
        window, ProgressLocation: {}, EndOfLine: {}, FileType: {File: 1},
        Range: class { constructor(start, end) { Object.assign(this, {start, end}); } },
        Position: class { constructor() { this.line = this.offset = 0; } },
        Uri: {parse: url => new URL(url)},
        env: {openExternal: uri => { events.push(uri.href); return true; }},
        workspace: {
            isTrusted: true, workspaceFolders: [{}],
            getWorkspaceFolder: () => ({}), asRelativePath: uri => uri.path.slice('/private/'.length),
            fs: {stat: () => ({type: 1})},
            openTextDocument: uri => documents.find(file => file.uri === uri),
            registerTextDocumentContentProvider() {}, onDidCloseTextDocument() {},
        },
        commands: {registerCommand: (name, handler) => { commands[name] = handler; }},
    });
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        events.push(options.method + ' ' + new URL(url).pathname);
        if (options.body) posts.push(JSON.parse(options.body));
        if (url.endsWith('/agents')) return Response.json({agents: [
            {id: 'software_developer', name: 'Разработчик'}, {id: 'helper', name: 'Помощник'},
        ]});
        return Response.json({draft_id: id, expires_in: 600});
    });
    activate({subscriptions: [], secrets: {get: () => JSON.stringify({origin, token: 'test-token'})}});
    return {commands, events, posts, errors, window};
}

for (const wholeFile of [false, true]) {
    test('previews and opens the ' + (wholeFile ? 'entire file' : 'selection') + ' with the chosen agent', async t => {
        const {commands, events, posts, errors, window} = editor(t, {wholeFile});
        await commands['aiagent.openDraft']();
        assert.deepEqual(errors, []);
        assert.deepEqual(events, ['GET /api/v1/vscode/agents', 'confirm', 'POST /api/v1/vscode/drafts', origin + '/#draft=' + id]);
        assert.equal(window.confirmation.modal, true);
        for (const text of [origin, '10 минут', 'только после отправки', 'Помощник', instruction, 'a.js']) {
            assert.ok(window.confirmation.detail.includes(text));
        }
        assert.deepEqual(posts, [{
            mode: 'review', agent: 'helper', instruction, filename: 'a.js', language: 'javascript',
            start_line: wholeFile ? 1 : 2, code: wholeFile ? documents[0].getText() : 'answer()',
        }]);
    });
}

test('project draft lists selected files and sends only project-relative paths', async t => {
    const {commands, posts, events, errors, window} = editor(t);
    await commands['aiagent.openProjectDraft'](documents[0].uri, documents.map(doc => doc.uri));
    assert.deepEqual(errors, []);
    assert.deepEqual(events, ['GET /api/v1/vscode/agents', 'confirm', 'POST /api/v1/vscode/drafts', origin + '/#draft=' + id]);
    assert.match(window.confirmation.detail, /a\.js.*\nlib\/b\.js/);
    assert.deepEqual(posts, [{mode: 'project_review', agent: 'helper', instruction, files: [
        {id: 'f1', path: 'a.js', language: 'javascript', code: documents[0].getText()},
        {id: 'f2', path: 'lib/b.js', language: 'javascript', code: documents[1].getText()},
    ]}]);
});

test('cancelling the confirmation or changing the reviewed file prevents upload', async t => {
    for (const approve of [false, true]) {
        const {commands, events, errors} = editor(t, {approve, changeFile: approve});
        await commands['aiagent.openDraft']();
        assert.deepEqual(events, ['GET /api/v1/vscode/agents', 'confirm']);
        if (approve) assert.match(errors[0], /Файл изменился/);
        else assert.deepEqual(errors, []);
    }
});
