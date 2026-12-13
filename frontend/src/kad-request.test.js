import assert from 'node:assert/strict';
import test from 'node:test';
import {legalChatRequest} from './kad-request.js';

test('a chat request opens the official case by number and identifies the requested act date', () => {
  const request = legalChatRequest('Прочитай в КАД определение от 24.11.2026 по делу А45‑18405/2025 и собери Word.');
  assert.equal(request.url, 'https://kad.arbitr.ru/Card?number=A45-18405%2F2025');
  assert.equal(request.actDate, '20261124');
});

test('routes only explicit court requests and accepts only official Court URLs', () => {
  assert.equal(legalChatRequest('Оцени договор из дела А45-18405/2025'), null);
  assert.equal(legalChatRequest('Открой https://kad.arbitr.ru.example/Card/0c47d0d8-614f-4aeb-a315-cce6c3478a49'), null);
  assert.equal(legalChatRequest('Найди в «ГАРАНТе» судебную практику по делу А45-18405/2025'), null);
  assert.deepEqual(legalChatRequest('Подбери судебную практику по неустойке'), {query: 'Подбери судебную практику по неустойке'});
});
