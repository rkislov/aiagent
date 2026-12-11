import test from 'node:test';
import assert from 'node:assert/strict';
import {MAX_ACT_TEXT, MAX_PDF, documentsInCase, fetchAct, parseCourtUrl, sameAct, selectedActText} from '../court.mjs';

const caseId = 'a0e3ca9d-056b-4aa9-b26a-57c0b9a2c992';
const act = 'b7fcc959-8dc8-4721-9747-57cadca2c68d';
const url = `https://kad.arbitr.ru/Document/Pdf/${caseId}/${act}/decision.pdf`;

test('only transfers explicit Chrome selections from the selected act and request tab', () => {
  const selected = parseCourtUrl(url.replace('/Document/Pdf/', '/Kad/PdfDocument/'));
  const tab = {id: 42, url: url + '?isAddStamp=True'};
  const info = {pageUrl: tab.url, selectionText: 'Суд установил обстоятельства и вынес определение.'};
  assert.deepEqual(selectedActText(info, tab, selected, 42), {status: 'text_ready', url: selected.url, text: info.selectionText});
  assert.equal(selectedActText(info, tab, selected, 17), null);
  assert.equal(selectedActText({...info, pageUrl: url.replace(act, caseId)}, tab, selected, 42), null);
  assert.equal(selectedActText({...info, selectionText: 'a'.repeat(MAX_ACT_TEXT + 1)}, tab, selected, 42), null);
});

test('only approved HTTPS card and act URLs of the selected case are returned', () => {
  const valid = parseCourtUrl(url + '?isAddStamp=True#page=1');
  assert.equal(valid.url, url);
  assert.equal(valid.caseId, caseId);
  assert.equal(parseCourtUrl('https://kad.arbitr.ru/Card?number=А45-18405/2025').number, '45-18405/2025');
  for (const other of [url.replace('https:', 'http:'), url.replace('kad.arbitr.ru', 'kad.arbitr.ru.invalid'),
    url.replace('kad.arbitr.ru', 'user@kad.arbitr.ru'), url.replace('decision.pdf', 'unsafe%0a.pdf'),
    'https://kad.arbitr.ru/Updates/UpdatesList']) {
    assert.equal(parseCourtUrl(other), null);
  }
  assert.deepEqual(documentsInCase([ {url, title: ' Решение '}, {url: url.replace(caseId, act), title: 'Чужое дело'}], valid),
    [{url, title: 'Решение'}]);
  const caseLink = parseCourtUrl('https://kad.arbitr.ru/Card?number=A45-18405/2025');
  const matching = url.replace('decision.pdf', 'A45-18405-2025_20261124_Opredelenie.pdf');
  assert.deepEqual(documentsInCase([{url, title: 'Другое дело'}, {url: matching, title: 'Определение'}], caseLink),
    [{url: matching, title: 'Определение'}]);
});

test('reads the selected act through its official redirect from the case tab', async () => {
  const alias = url.replace('/Document/Pdf/', '/Kad/PdfDocument/');
  const stamped = url + '?isAddStamp=True';
  const result = await fetchAct(alias, MAX_PDF, true, async (target, options) => {
    assert.equal(target, alias);
    assert.equal(options.credentials, 'include');
    assert.equal(options.mode, 'same-origin');
    assert.equal(options.redirect, 'follow');
    const response = new Response('%PDF-1.6 example', {headers: {'Content-Type':'application/pdf'}});
    Object.defineProperty(response, 'url', {value: stamped});
    return response;
  });
  assert.equal(result.status, 'ready');
  assert.equal(atob(result.data), '%PDF-1.6 example');
  assert.equal(result.url, stamped);
  assert(sameAct(parseCourtUrl(alias), parseCourtUrl(result.url)));
  assert(!sameAct(parseCourtUrl(alias), parseCourtUrl(stamped.replace(act, caseId))));
  assert(!sameAct(parseCourtUrl(alias), parseCourtUrl(stamped.replace('kad.arbitr.ru', 'ras.arbitr.ru'))));
});

test('declines HTML challenges, invalid files and oversized responses', async () => {
  const html = await fetchAct(url, MAX_PDF, true, async () =>
    new Response('<html>Проверка</html>', {headers: {'Content-Type': 'text/html'}}));
  assert.deepEqual(html, {status: 'manual'});
  const invalid = await fetchAct(url, MAX_PDF, true, async () =>
    new Response('unrelated', {headers: {'Content-Type': 'application/pdf'}}));
  assert.equal(invalid.status, 'error');
  const large = await fetchAct(url, MAX_PDF, true, async () => new Response(new Uint8Array(MAX_PDF + 1)));
  assert.match(large.error, /12 МиБ/);
});
