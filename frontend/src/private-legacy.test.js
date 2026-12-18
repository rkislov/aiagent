import {test} from 'node:test';
import assert from 'node:assert/strict';
import {CFB, utils, write} from '@e965/xlsx';
import {zipSync} from 'fflate';
import {legacyText} from './private-legacy.js';

const bytes = text => new TextEncoder().encode(text);

function compound(name, data, macro = false) {
  const ole = CFB.utils.cfb_new();
  CFB.utils.cfb_add(ole, name, data);
  if (macro) CFB.utils.cfb_add(ole, 'Macros/VBA/Module', bytes('not document text'));
  return new Uint8Array(CFB.write(ole, {type:'array'}));
}

function word(macro) {
  // Word 6/95: a single, unformatted Windows-1251 text run at fcMin.
  const stream = Buffer.alloc(519);
  stream.writeUInt16LE(0xa5dc, 0);
  stream.writeUInt16LE(0x65, 2);
  stream.writeUInt16LE(0x419, 6);
  stream.writeUInt32LE(512, 24);
  stream.writeUInt32LE(stream.length, 28);
  stream.set([0xcf, 0xf0, 0xe8, 0xe2, 0xe5, 0xf2, 13], 512);
  return compound('WordDocument', stream, macro);
}

function presentation() {
  function record(type, data, container = false) {
    const header = Buffer.alloc(8);
    header.writeUInt16LE(container ? 15 : 0, 0);
    header.writeUInt16LE(type, 2);
    header.writeUInt32LE(data.length, 4);
    return Buffer.concat([header, data]);
  }
  const text = value => record(4000, Buffer.from(value, 'utf16le'));
  return compound('PowerPoint Document', Buffer.concat([
    record(1006, text('План проекта https://example.test/plan'), true),
    record(1008, text('Заметка докладчика'), true),
  ]));
}

function workbook(bookType) {
  const book = utils.book_new();
  const sheet = utils.aoa_to_sheet([['Проект', null, 'Цена', 'Скрытый столбец'], ['Поставка', null, 123]]);
  sheet['!cols'] = [{}, {}, {}, {hidden:true}];
  utils.cell_set_hyperlink(sheet.A2, 'https://example.test/project');
  utils.book_append_sheet(book, sheet, 'План');
  utils.book_append_sheet(book, utils.aoa_to_sheet([['Личные данные']]), 'Черновик');
  utils.book_set_sheet_visibility(book, 1, 1);
  return new Uint8Array(write(book, {type:'array', bookType, cellStyles:true, compression:true}));
}

test('binary Word documents and templates decode Cyrillic from the document stream', async () => {
  for (const format of ['doc', 'dot']) assert.deepEqual(await legacyText(format, word()), {text:'Привет', links:[]});
});

test('legacy PowerPoint reads slides and omits notes', async () => {
  for (const format of ['ppt', 'pps', 'pot']) {
    const {text, links} = await legacyText(format, presentation());
    assert.match(text, /План проекта/);
    assert.doesNotMatch(text, /Заметка/);
    assert.deepEqual(links, ['https://example.test/plan']);
  }
});

test('XLS, XLT and XLSB keep visible cells aligned and protect hyperlinks without following them', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('unexpected network request'); });
  for (const format of ['xls', 'xlt', 'xlsb']) {
    const {text, links} = await legacyText(format, workbook(format === 'xlt' ? 'xls' : format));
    assert.equal(text, 'Лист: План\nПроект\t\tЦена\nПоставка (https://example.test/project)\t\t123');
    assert.deepEqual(links, ['https://example.test/project']);
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test('RTF handles escaped Cyrillic, inline styles and hidden hyperlink targets', async () => {
  const rtf = String.raw`  {\rtf1\ansi\ansicpg1251 \'cf\'f0\'e8\'e2\'e5\'f2\par test.{\b family}@example.test
    {\field{\*\fldinst HYPERLINK "https://example.test/hidden"}{\fldrslt link}}}`;
  const result = await legacyText('rtf', bytes(rtf));
  assert.match(result.text, /Привет/);
  assert.match(result.text, /test\.family@example\.test/);
  assert.deepEqual(result.links, ['https://example.test/hidden']);
});

test('links on partial runs do not split emails or damage literal multiplication signs', async () => {
  const rtf = String.raw`{\rtf1\ansi 3 * 5 = 15 {\field{\*\fldinst HYPERLINK "https://example.test/a b"}{\fldrslt test.}}family@example.test}`;
  const result = await legacyText('rtf', bytes(rtf));
  assert.equal(result.text, '3 * 5 = 15 test.family@example.test (https://example.test/a b)');
  assert.deepEqual(result.links, ['https://example.test/a b']);
});

test('rejects mismatched files, macros, incomplete or empty documents and excessive text', async () => {
  for (const format of ['doc','dot','ppt','pps','pot','xls','xlt','xlsb','rtf'])
    await assert.rejects(legacyText(format, bytes('fake document')), /формат/);
  await assert.rejects(legacyText('doc', word(true)), /макрос/);
  await assert.rejects(legacyText('xls', word()), /формат/);
  await assert.rejects(legacyText('xlsb', workbook('xlsx')), /формат/);
  await assert.rejects(legacyText('rtf', bytes('{\\rtf1 incomplete')), /формат/);
  await assert.rejects(legacyText('rtf', bytes('{\\rtf1 {\\pict\\pngblip 00000000}}')), /нет видимого текста/);
  await assert.rejects(legacyText('rtf', bytes('{\\rtf1 ' + 'x'.repeat(100001) + '}')), /100 000/);
  const large = zipSync({'xl/workbook.bin':new Uint8Array(12 * 1024 * 1024 + 1)});
  await assert.rejects(legacyText('xlsb', large), /слишком велика/);
});
