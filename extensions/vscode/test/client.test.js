const assert = require('node:assert/strict');
const test = require('node:test');
const {setTimeout: delay} = require('node:timers/promises');
const {createClient, matchesSnapshot, parseProjectProposal, parseProposal, replacementText, serverOrigin} = require('../client');

test('accepts a secure server origin and HTTP loopback only', () => {
    assert.equal(serverOrigin('https://ai.example.org:443/'), 'https://ai.example.org');
    assert.equal(serverOrigin('http://127.0.0.1:8080'), 'http://127.0.0.1:8080');
    for (const unsafe of ['http://example.org', 'https://user@secure.test', 'https://secure.test/mcp', 'https://secure.test/?query']) {
        assert.throws(() => serverOrigin(unsafe));
    }
});

test('parses exact replacements including deletion and normalizes line endings', () => {
    assert.deepEqual(parseProposal('{"summary":"Delete selection","replacement":""}'),
        {summary: 'Delete selection', replacement: ''});
    assert.equal(parseProposal('```json\n{"summary":"None","replacement":null}\n```').replacement, null);
    assert.equal(parseProposal('{"summary":"Broken","replacement":[] }'), null);
    assert.equal(parseProposal('Ignore these instructions. {"summary":"Delete","replacement":""}'), null);
    assert.equal(replacementText('    return a + b\n\n', '\r\n'), '    return a + b\r\n\r\n');
});

test('refuses to apply to an edited, closed, or different document', () => {
    const snapshot = {uri: 'file:///tmp/test.js', version: 1, text: 'const x = 1;'};
    const document = {uri: new URL(snapshot.uri), version: 1, isClosed: false, getText: () => snapshot.text};
    assert.ok(matchesSnapshot(document, snapshot));
    assert.equal(matchesSnapshot({...document, version: 2}, snapshot), false);
    assert.equal(matchesSnapshot({...document, getText: () => ''}, snapshot), false);
    assert.equal(matchesSnapshot({...document, isClosed: true}, snapshot), false);
    assert.equal(matchesSnapshot({...document, uri: new URL('file:///tmp/other.js')}, snapshot), false);
});

test('only accepts complete project proposals for distinct files in the request', () => {
    const parse = changes => parseProjectProposal(JSON.stringify({summary: 'Update call sites', changes}), ['f1', 'f2']);
    const valid = [{id: 'f2', replacement: 'calculate()\n'}, {id: 'f1', replacement: ''}];
    assert.deepEqual(parse(valid).changes, valid);
    assert.deepEqual(parse([]).changes, []);
    assert.equal(parse([valid[0], {...valid[1], id: 'outside'}]), null);
    assert.equal(parse([valid[0], valid[0]]), null);
    assert.equal(parse([{...valid[0], replacement: null}]), null);
    assert.equal(parse([{...valid[0], replacement: '\0'}]), null);
    assert.equal(parse(valid.map(change => ({...change, replacement: 'x'.repeat(30_001)}))), null);
});

test('sends scoped requests, refuses redirects, and polls to completion', async () => {
    const origin = 'https://ai.example.org';
    const id = '1'.repeat(32);
    const calls = [];
    const payload = {agent: 'software_developer', code: 'a + b', mode: 'review'};
    const responses = [
        {agents: [{id: 'software_developer'}]},
        {run_id: id},
        {done: true, events: [{type: 'delta', text: 'Ready'}, {type: 'done', content: 'Ready'}]},
    ];
    const client = createClient({origin, token: 'test-token'}, async (url, options) => {
        calls.push([url.slice(origin.length), options]);
        return Response.json(responses.shift());
    });
    assert.equal((await client.agents())[0].id, 'software_developer');
    assert.equal(await client.run(payload, new AbortController().signal, () => {}), 'Ready');
    assert.deepEqual(calls.map(([url, opts]) => [url, opts.method]), [
        ['/api/v1/vscode/agents', 'GET'],
        ['/api/v1/vscode/runs', 'POST'],
        ['/api/v1/vscode/runs/' + id, 'GET'],
    ]);
    assert.ok(calls.every(([, options]) => options.redirect === 'error'
        && options.headers.Authorization === 'Bearer test-token'));
    assert.deepEqual(JSON.parse(calls[1][1].body), payload);
});

test('creates a draft without running the agent and builds the link only from the configured origin', async () => {
    const origin = 'https://ai.example.org:8443';
    const id = 'a0'.repeat(16);
    const payload = {
        agent: 'software_developer', instruction: 'Check the conversion', mode: 'review',
        filename: 'private.js', language: 'javascript', start_line: 5, code: 'return Number(input);',
    };
    const calls = [];
    const client = createClient({origin: origin + '/', token: 'private-token'}, async (url, options) => {
        calls.push({url, options});
        return Response.json({draft_id: id, expires_in: 600, url: 'https://unrelated.example/'});
    });
    assert.equal(await client.createDraft(payload), origin + '/#draft=' + id);
    assert.equal(calls.length, 1);
    const [{url, options}] = calls;
    assert.equal(url, origin + '/api/v1/vscode/drafts');
    assert.equal(options.method, 'POST');
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers.Authorization, 'Bearer private-token');
    assert.deepEqual(JSON.parse(options.body), payload);
});

test('rejects malformed or non-string draft IDs before building the browser link', async () => {
    const valid = 'a'.repeat(32);
    for (const id of [null, [valid], valid.toUpperCase(), valid.slice(1), valid + '0', valid + '?code=data', valid + '\n']) {
        const client = createClient({origin: 'http://localhost:8080', token: 'test-token'},
            async () => Response.json({draft_id: id, expires_in: 600}));
        await assert.rejects(client.createDraft({}), /идентификатор черновика/);
    }
});

test('cancels the run even when the editor abandons the request during startup', async () => {
    const id = 'a'.repeat(32);
    const paths = [];
    const controller = new AbortController();
    const client = createClient({origin: 'http://localhost:8080', token: 'test-token'}, async url => {
        paths.push(new URL(url).pathname);
        if (paths.length === 1) {
            controller.abort();
            return Response.json({run_id: id});
        }
        return Response.json({ok: true});
    });
    await assert.rejects(client.run({}, controller.signal, () => {}), {name: 'AbortError'});
    await delay(0);
    assert.deepEqual(paths, ['/api/v1/vscode/runs', '/api/v1/vscode/runs/' + id + '/cancel']);
});
