import test from 'node:test';
import assert from 'node:assert/strict';
import {MAX_PDF, documentsInCase, fetchAct, parseCourtUrl} from '../court.mjs';

const caseId = 'a0e3ca9d-056b-4aa9-b26a-57c0b9a2c992';
const act = 'b7fcc959-8dc8-4721-9747-57cadca2c68d';
const url = `https://kad.arbitr.ru/Document/Pdf/${caseId}/${act}/decision.pdf`;

test('only approved HTTPS card and act URLs of the selected case are returned', () => {
  const valid = parseCourtUrl(url + '?isAddStamp=True#page=1');
  assert.equal(valid.url, url);
  assert.equal(valid.caseId, caseId);
  for (const other of [url.replace('https:', 'http:'), url.replace('kad.arbitr.ru', 'kad.arbitr.ru.invalid'),
    url.replace('kad.arbitr.ru', 'user@kad.arbitr.ru'), url.replace('decision.pdf', 'unsafe%0a.pdf'),
    'https://kad.arbitr.ru/Updates/UpdatesList']) {
    assert.equal(parseCourtUrl(other), null);
  }
  assert.deepEqual(documentsInCase([ {url, title: ' Решение '}, {url: url.replace(caseId, act), title: 'Чужое дело'}], caseId),
    [{url, title: 'Решение'}]);
});

test('retrieves a validated PDF with the browser session and declines HTML or redirects', async () => {
  const result = await fetchAct(parseCourtUrl(url), AbortSignal.timeout(1000), async (target, options) => {
    assert.equal(target, url);
    assert.equal(options.credentials, 'include');
    assert.equal(options.redirect, 'manual');
    return new Response('%PDF-1.6 example', {headers: {'Content-Type':'application/pdf'}});
  });
  assert.equal(result.status, 'ready');
  assert.equal(atob(result.data), '%PDF-1.6 example');
  const html = await fetchAct(parseCourtUrl(url), undefined, async () =>
    new Response('<html>Проверка</html>', {headers: {'Content-Type': 'text/html'}}));
  assert.deepEqual(html, {status: 'manual'});
  const invalid = await fetchAct(parseCourtUrl(url), undefined, async () =>
    new Response('unrelated', {headers: {'Content-Type': 'application/pdf'}}));
  assert.equal(invalid.status, 'error');
  const large = await fetchAct(parseCourtUrl(url), undefined, async () => new Response(new Uint8Array(MAX_PDF + 1)));
  assert.match(large.error, /12 МиБ/);
});
