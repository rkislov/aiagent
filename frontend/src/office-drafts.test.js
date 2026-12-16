import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {setImmediate as settle} from 'node:timers/promises';
import test from 'node:test';
import {draftLink} from '../../superagent/web/static/office-draft.mjs';

const origin = 'https://chat.example:1443';
const draft = {draft_id: 'abcdef01'.repeat(4), expires_in: 600};
const expectedUrl = origin + '/#draft=' + draft.draft_id;

class Control extends EventTarget {
  value = '';
  options = [];
  replaceChildren(...options) {
    this.options = options;
    this.value = options[0]?.value || '';
  }
  removeAttribute(name) { delete this[name]; }
  trigger(type) { this.dispatchEvent(new Event(type)); }
}

function panel(t, app, office) {
  const html = readFileSync(new URL('../../superagent/web/static/' + app + '.html', import.meta.url), 'utf8');
  const controls = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(([, id]) => [id, new Control()]));
  const requests = [];
  const opened = [];
  const api = {
    agents: {agents: [{id: 'assistant', name: 'assistant'}, {id: 'law', name: 'lawyer_rf'}]},
    models: {models: ['local:review']},
    selection: {id: 'a'.repeat(32)}, files: {id: 'b'.repeat(32)}, drafts: draft, analyze: {answer: 'Готово'},
  };
  if (office) {
    office.context.ui = {openBrowserWindow: url => opened.push([url])};
    office.AsyncResultStatus = {Succeeded: 'ok'};
    office.CoercionType = {Text: 'text'};
  }
  t.mock.method(globalThis, 'setTimeout', () => {});
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    const body = typeof options.body === 'string' ? JSON.parse(options.body) : options.body;
    requests.push({path, ...options, body});
    return Response.json(await api[path.split('/').at(-1)]);
  });
  const globals = {
    window: {Office: office, location: {origin}, setTimeout, clearTimeout, addEventListener() {},
      open: (...args) => { opened.push(args); return null; }},
    document: {getElementById: id => controls[id], createElement: () => new Control()},
    Office: office,
    Option: class { constructor(text, value) { Object.assign(this, {text, value}); } },
    localStorage: {getItem: () => 'private-token', setItem() {}},
  };
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, {value, configurable: true});
    t.after(() => original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]);
  }
  return {controls, requests, opened};
}

test('Office only opens a same-origin draft fragment and retains a link if popups are blocked', t => {
  const {controls, opened} = panel(t, 'word', {context: {}});
  const link = controls['draft-link'];
  const chat = draftLink(link);
  Office.context.ui.openBrowserWindow = () => { throw new Error('Unsupported'); };
  chat.open({...draft, url: 'https://elsewhere.example/'});
  assert.deepEqual(opened, [[expectedUrl, '_blank', 'noopener,noreferrer']]);
  assert.equal(link.href, expectedUrl);
  assert.equal(link.hidden, false);
  for (const id of [null, draft.draft_id + '?text=private', draft.draft_id.toUpperCase(), [draft.draft_id]]) {
    assert.throws(() => chat.open({draft_id: id}), /черновик/);
    assert.equal(link.href, undefined);
    assert.equal(link.hidden, true);
  }
  assert.equal(opened.length, 1);
});

test('Word uploads the selection once and prepares the chosen agent without starting a run', async t => {
  const {controls, requests, opened} = panel(t, 'word', {
    HostType: {Word: 'Word'}, onReady: callback => callback({host: 'Word'}),
    context: {document: {getSelectedDataAsync: (_, done) => done({status: 'ok', value: 'Срок поставки'})}},
  });
  controls.scope.querySelector = () => ({value: 'selection'});
  await import('../../superagent/web/static/word.mjs');
  await settle();
  controls.agent.value = 'law';
  controls.message.value = ' Уточни срок ';
  controls['open-chat'].trigger('click');
  await settle();
  assert.deepEqual(requests.map(r => r.path), ['/api/v1/word/agents', '/api/v1/word/files/selection', '/api/v1/word/drafts']);
  assert.deepEqual(requests[1].body, {text: 'Срок поставки'});
  assert.deepEqual(requests[2].body, {agent: 'law', message: 'Уточни срок', file_id: 'a'.repeat(32)});
  assert.equal(requests[2].headers.Authorization, 'Bearer private-token');
  assert.equal(requests[2].credentials, 'omit');
  assert.deepEqual(opened, [[expectedUrl]]);
});

test('Word uploads and closes a complete DOCX, then sends only the file ID with the task', async t => {
  let closed = false;
  const file = {
    size: 3, sliceCount: 1,
    getSliceAsync: (_, done) => done({status: 'ok', value: {data: [1, 2, 3]}}),
    closeAsync(done) { closed = true; done({status: 'ok'}); },
  };
  const {controls, requests, opened} = panel(t, 'word', {
    HostType: {Word: 'Word'}, onReady: callback => callback({host: 'Word'}), FileType: {Compressed: 'docx'},
    context: {document: {
      getFilePropertiesAsync: done => done({status: 'ok', value: {url: 'https://files.example/Contract.docx'}}),
      getFileAsync: (_, options, done) => done({status: 'ok', value: file}),
    }},
  });
  controls.scope.querySelector = () => ({value: 'full'});
  await import('../../superagent/web/static/word.mjs?full');
  await settle();
  controls.message.value = 'Проверь договор';
  controls['open-chat'].trigger('click');
  await settle();
  assert.equal(closed, true);
  assert.deepEqual(requests.map(r => r.path), ['/api/v1/word/agents', '/api/v1/word/files', '/api/v1/word/drafts']);
  assert.equal(requests[1].headers['X-Office-Filename'], 'Contract.docx');
  assert.deepEqual(await requests[1].body.bytes(), new Uint8Array([1, 2, 3]));
  assert.deepEqual(requests[2].body, {agent: 'assistant', message: 'Проверь договор', file_id: 'b'.repeat(32)});
  assert.deepEqual(opened, [[expectedUrl]]);
});

test('Outlook keeps a manual draft separate from direct analysis and ignores a stopped request', async t => {
  const {controls, requests, opened} = panel(t, 'outlook');
  await import('../../superagent/web/static/outlook.js?manual');
  await settle();
  controls['pasted-mail'].value = 'Текст письма';
  controls['pasted-mail'].trigger('input');
  controls.mode.value = 'reply';
  controls.instruction.value = 'Укажи срок.';
  controls.agent.value = 'law';
  controls['open-chat'].trigger('click');
  await settle();
  assert.deepEqual(requests.map(r => r.path), ['/api/v1/outlook/models', '/api/v1/outlook/agents', '/api/v1/outlook/drafts']);
  const {agent, message, mail} = requests.at(-1).body;
  assert.equal(agent, 'law');
  assert.match(message, /черновик ответа.*Укажи срок/s);
  assert.deepEqual(mail, {body: 'Текст письма', attachments: [], sender: '', subject: '', truncated: false});
  assert.deepEqual(opened, [[expectedUrl, '_blank', 'noopener,noreferrer']]);
  controls.analysis.trigger('submit');
  await settle();
  assert.equal(requests.at(-1).path, '/api/v1/outlook/analyze');
  assert.deepEqual(requests.at(-1).body, {...mail, model: 'local:review', mode: 'reply'});
  assert.equal(controls.answer.textContent, 'Готово');
  controls['open-chat'].trigger('click');
  controls.stop.trigger('click');
  await settle();
  assert.equal(requests.at(-1).signal.aborted, true);
  assert.equal(opened.length, 1);
  assert.equal(controls['draft-link'].href, undefined);
});

test('Outlook sends attachment metadata only and suppresses a draft if the open message changes', async t => {
  const mailbox = {item: {
    itemId: 'original', itemType: 'message', subject: 'Договор', from: {displayName: 'Иван'},
    body: {getAsync: (_, done) => done({status: 'ok', value: 'Сроки'})},
    attachments: [{name: 'договор.docx', size: 12, content: 'private', id: 'secret'}],
  }};
  const {controls, requests, opened} = panel(t, 'outlook', {
    HostType: {Outlook: 'Outlook'}, onReady: async () => ({host: 'Outlook'}),
    MailboxEnums: {ItemType: {Message: 'message'}}, context: {mailbox},
  });
  await import('../../superagent/web/static/outlook.js?hosted');
  await settle();
  controls.mode.value = 'triage';
  controls['open-chat'].trigger('click');
  mailbox.item = {...mailbox.item, itemId: 'new', subject: 'Новые сроки'};
  await settle();
  assert.equal(requests.at(-1).path, '/api/v1/outlook/drafts');
  assert.deepEqual(requests.at(-1).body.mail, {
    subject: 'Договор', sender: 'Иван', body: 'Сроки', attachments: [{name: 'договор.docx', size: 12}], truncated: false,
  });
  assert.equal(controls.subject.textContent, 'Новые сроки');
  assert.match(controls.status.textContent, /другое письмо/);
  assert.equal(opened.length, 0);
});
