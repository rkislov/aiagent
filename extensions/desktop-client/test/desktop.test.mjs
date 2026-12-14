import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {unzipSync, strFromU8} from 'fflate';
import {checkedSettings, clientRequest, DEFAULT_SETTINGS, directReply, endpoint, remoteRun} from '../src/api.mjs';
import {exportWord, readDocument} from '../src/documents.mjs';
import {createDraft, prepare} from '../src/privacy.mjs';

test('local connection is strictly loopback, remote connection requires HTTPS and both reject redirects', async () => {
  for (const address of [
    'http://localhost:11434', 'http://127.0.0.1.attacker.test', 'http://127.1', 'http://2130706433',
    'http://local:password@127.0.0.1', 'http://127.0.0.1/api', 'http://127.0.0.1/?secret=1',
  ]) assert.throws(() => endpoint(address, true), /локальный/);
  assert.equal(endpoint('http://[::1]:11434/', true), 'http://[::1]:11434');
  assert.throws(() => endpoint('http://example.test'), /HTTPS/);
  const request = clientRequest(async (_url, options) => {
    assert.equal(options.redirect, 'error');
    return Response.json({ok: true});
  });
  assert.equal((await request('https://example.test', '/api/v1/models')).ok, true);
  assert.equal(checkedSettings(DEFAULT_SETTINGS).theme, 'auto');
});

test('local verification rejects cloud models even when a name look-alike can be found', async () => {
  const request = async (_origin, path) => {
    if (path === '/api/tags') return {models: [{name: DEFAULT_SETTINGS.localModel, details: {format: 'gguf'}}]};
    if (path === '/api/show') return {details: {format: 'gguf'}, remote_host: 'https://remote.test'};
    assert.fail('Unexpected path: ' + path);
  };
  await assert.rejects(prepare(request, DEFAULT_SETTINGS, {task: 'Проверка', document: 'Текст'}, undefined, () => {}), /не подтвердила/);
});

test('a Word hyperlink target is masked independently of model recognition and restored in the exported document', async () => {
  const request = async (_origin, path) => {
    if (path === '/api/tags') return {models: [{name: DEFAULT_SETTINGS.localModel, details: {format: 'gguf'}}]};
    if (path === '/api/show') return {details: {format: 'gguf'}, capabilities: ['completion']};
    assert.equal(path, '/api/chat');
    return {done: true, message: {content: '{"entities":[]}'}};
  };
  const target = 'https://docs.example.test/ops/manual?edition=2&team=receiving';
  const source = `Сверь регламент (${target}).`;
  const draft = await prepare(request, DEFAULT_SETTINGS, {task: 'Анализ', document: source, linkTargets: [target]}, undefined, () => {});
  const masked = draft.preview().document;
  assert.match(masked, /\[\[AIA-\w+-INTERNAL-1\]\]/);
  assert(!draft.payload().message.includes(target));
  assert.deepEqual(draft.unusedValues('Без ссылки'), [target]);
  assert.deepEqual(draft.unusedValues(masked), []);
  const exported = exportWord(draft.restore(masked));
  const xml = strFromU8(unzipSync(exported)['word/document.xml']);
  assert(xml.includes(target.replace('&', '&amp;')));
  assert(!xml.includes('[[AIA-'));
});

test('privacy run sends only masked text, keeps identifiers locally and preserves guard against stale markers', async () => {
  const task = 'Проверь данные и код ТЕСТ-321.';
  const source = 'ООО «Проба», ИНН 7701234567. Общество с ограниченной ответственностью «Вторая сторона». Контакт test@example.test. Сверь СТО РЗ-12 и статью 421 ГК РФ.';
  const draft = createDraft(task, source);
  draft.conceal('ТЕСТ-321');
  const outbound = draft.payload();
  assert(outbound.message.includes('статью 421 ГК РФ'));
  for (const literal of ['Проба', 'Вторая сторона', '7701234567', 'test@example.test', 'РЗ-12', 'ТЕСТ-321']) assert(!outbound.message.includes(literal));
  assert.equal(draft.restore(draft.preview().document), source);
  assert.throws(() => draft.restore('[[AIA-0123456789AB-PERSON-1]]'), /неизвестную/);
  const id = '1'.repeat(32);
  const request = async (_origin, path, {body, token}) => {
    assert.equal(token, 'test-only');
    if (path === '/api/v1/runs') {
      assert.equal(body.masked_document, true);
      assert.equal(body.session_id, undefined);
      assert.equal(body.agent, undefined);
      return {run_id: id};
    }
    assert.equal(path, '/api/v1/runs/' + id);
    return {done: true, events: [{type: 'done', content: draft.preview().task}]};
  };
  const received = await remoteRun(request, {settings: DEFAULT_SETTINGS, token: 'test-only', payload: outbound, progress: () => {}});
  assert.equal(draft.restore(received), task);
});

test('stopping a remote run sends cancellation even if stop arrives before the POST has returned', async () => {
  const controller = new AbortController();
  const id = '2'.repeat(32);
  const calls = [];
  const request = async (_origin, path) => {
    calls.push(path);
    if (path === '/api/v1/runs') {
      controller.abort();
      return {run_id: id};
    }
    return {};
  };
  await assert.rejects(remoteRun(request, {
    settings: DEFAULT_SETTINGS, token: 'test-only', payload: {message: 'test'}, signal: controller.signal, progress: () => {},
  }), {name: 'AbortError'});
  assert.deepEqual(calls, ['/api/v1/runs', '/api/v1/runs/' + id + '/cancel']);
});

test('direct API adapters use the selected protocol, send credentials in headers and read only answer text', async () => {
  const examples = [
    ['openai', '/chat/completions', 'Authorization', 'Bearer example-token', {choices: [{message: {content: 'OK'}}]}],
    ['anthropic', '/messages', 'x-api-key', 'example-token', {content: [{type: 'thinking', text: 'hidden'}, {type: 'text', text: 'OK'}]}],
    ['gemini', '/models/gemini-test:generateContent', 'x-goog-api-key', 'example-token', {
      candidates: [{content: {parts: [{text: 'hidden', thought: true}, {text: 'OK'}]}}],
    }],
  ];
  for (const [directKind, method, header, value, response] of examples) {
    const settings = {...DEFAULT_SETTINGS, directKind, directAddress: 'https://models.example.test/v1', directModel: 'gemini-test'};
    const request = async (origin, path, options) => {
      assert.equal(origin, settings.directAddress);
      assert.equal(path, method);
      assert.equal(options.headers[header], value);
      assert(!JSON.stringify(options.body).includes('example-token'));
      return response;
    };
    assert.equal(await directReply(request, settings, 'example-token', [{role: 'user', content: 'Проверка'}]), 'OK');
  }
});

function simplePDF() {
  const content = 'BT /F1 14 Tf 50 700 Td (Document check) Tj ET';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    '<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ];
  let pdf = '%PDF-1.4\n';
  const lengths = ['0000000000 65535 f '];
  for (const [index, object] of objects.entries()) {
    lengths.push(String(pdf.length).padStart(10, '0') + ' 00000 n ');
    pdf += (index + 1) + ' 0 obj\n' + object + '\nendobj\n';
  }
  return pdf + 'xref\n0 6\n' + lengths.join('\n') + '\ntrailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + pdf.length + '\n%%EOF\n';
}

test('reads text, Word and the PDF text layer on the device; result Word uses A4 and justified paragraphs', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'aiagent-desktop-test-'));
  try {
    const source = 'Договор & документы\nСрок указан в п. 2.';
    const docx = exportWord(source);
    const parts = unzipSync(docx);
    const xml = strFromU8(parts['word/document.xml']);
    assert.match(xml, /w:val="both"/);
    assert.match(xml, /w:firstLine="709"/);
    assert.match(xml, /w:w="11906" w:h="16838"/);
    await writeFile(join(directory, 'report.docx'), docx);
    await writeFile(join(directory, 'source.txt'), source);
    await writeFile(join(directory, 'scan.pdf'), simplePDF());
    assert.equal((await readDocument(join(directory, 'report.docx'))).text, source);
    assert.equal((await readDocument(join(directory, 'source.txt'))).text, source);
    assert.match((await readDocument(join(directory, 'scan.pdf'))).text, /Document check/);
  } finally {
    await rm(directory, {recursive: true, force: true});
  }
});
