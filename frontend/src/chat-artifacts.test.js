import assert from 'node:assert/strict';
import test from 'node:test';
import {quoteResult, answerArtifacts, artifactUrl, resolveSandboxLink} from './chat-artifacts.js';

const document = {id: 'a'.repeat(32), name: 'Файл.docx', extension: 'docx', url: 'https://unrelated.example'};
const second = {...document, id: 'b'.repeat(32), name: 'Таблица.xlsx', extension: 'xlsx'};
const create = file => ({role: 'tool', skill: 'office_create', status: 'ok', output: {file}});

test('lists all saved files after their answer without including read sources or earlier results', () => {
  const turn = [{role: 'user'}, create(document), {...create(document), skill: 'office_read'},
    create(second), create(document), {role: 'assistant', text: 'Работаю'},
    {role: 'assistant', messageId: 7}, {role: 'user'}, {role: 'assistant', messageId: 8},
    {role: 'user'}, {...create(second), status: 'error'}, {role: 'assistant', messageId: 9}];
  const {filesByAnswer, movedToAnswer} = answerArtifacts(turn);
  assert.deepEqual([...movedToAnswer], [1, 3, 4]);
  assert.deepEqual([...filesByAnswer.entries()], [[6, [document, second]]]);
});

test('maps a sandbox link only to a unique real filename from that answer', () => {
  const url = 'sandbox:/mnt/data/' + encodeURIComponent(document.name);
  assert.equal(resolveSandboxLink(url, [document]), '/api/files/' + document.id + '/download');
  assert.equal(resolveSandboxLink('sandbox:/mnt/data/other.docx', [document]), '');
  assert.equal(resolveSandboxLink(url, [document, {...document, id: second.id}]), '');
  assert.equal(artifactUrl({...document, id: '../invalid'}), '');
});

test('keeps unsaved and interrupted downloads in place, even if a later request returns the same file', () => {
  const turn = [create(document), {role: 'assistant', text: 'Пишу'}, {role: 'user'},
    create(document), {role: 'assistant', messageId: 3}, create(second)];
  const {filesByAnswer, movedToAnswer} = answerArtifacts(turn);
  assert.deepEqual([...movedToAnswer], [3]);
  assert.deepEqual([...filesByAnswer], [[4, [document]]]);
});

test('quotes only the selection, keeps the draft and names the PDF page', () => {
  const pdf = {...document, extension:'pdf'};
  assert.equal(quoteResult('Черновик', 'Цена\r\n100', pdf, 3),
    'Черновик\n\nИзмени только выделенный фрагмент на странице 3.\n\n> Цена\n> 100\n\nЧто изменить: ');
  assert.match(quoteResult('', 'Срок', document, 1), /DOCX с исправлениями Word/);
  assert.doesNotMatch(quoteResult('', 'Анализ', null, 1), /DOCX|странице/);
});
