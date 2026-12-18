import {test} from 'node:test';
import assert from 'node:assert/strict';
import {CFB, utils, write} from '@e965/xlsx';
import {unzipSync, zipSync} from 'fflate';
import {legacyText} from './private-legacy.js';

const bytes = text => new TextEncoder().encode(text);

function compound(name, data, macro = false) {
  const ole = CFB.utils.cfb_new();
  CFB.utils.cfb_add(ole, name, data);
  if (macro) CFB.utils.cfb_add(ole, 'Macros/VBA/Module', bytes('not document text'));
  return new Uint8Array(CFB.write(ole, {type:'array'}));
}

function word(macro, prefix = 0, declaredLength = prefix + 7) {
  // Word 6/95: a single, unformatted Windows-1251 text run at fcMin.
  const stream = Buffer.alloc(519 + prefix);
  stream.writeUInt16LE(0xa5dc, 0);
  stream.writeUInt16LE(0x65, 2);
  stream.writeUInt16LE(0x419, 6);
  stream.writeUInt32LE(512, 24);
  stream.writeUInt32LE(512 + declaredLength, 28);
  stream.fill('x', 512, 512 + prefix);
  stream.set([0xcf, 0xf0, 0xe8, 0xe2, 0xe5, 0xf2, 13], 512 + prefix);
  return compound('WordDocument', stream, macro);
}

function presentation(prefix = '', titles = []) {
  function record(type, data, container = false) {
    const header = Buffer.alloc(8);
    header.writeUInt16LE(container ? 15 : 0, 0);
    header.writeUInt16LE(type, 2);
    header.writeUInt32LE(data.length, 4);
    return Buffer.concat([header, data]);
  }
  const text = value => record(4000, Buffer.from(value, 'utf16le'));
  if (titles.length) {
    const slides = titles.map(({name, isTitle}) => record(1006, Buffer.concat([
      record(3999, Buffer.from([isTitle ? 0 : 1, 0, 0, 0])),
      text(name),
    ]), true));
    return compound('PowerPoint Document', Buffer.concat(slides));
  }
  return compound('PowerPoint Document', Buffer.concat([
    record(1006, text(prefix + 'План проекта https://example.test/plan'), true),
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
    assert.match(text, /^Слайд 1\nПлан проекта/);
    assert.doesNotMatch(text, /Заметка/);
    assert.deepEqual(links, ['https://example.test/plan']);
  }
});

test('legacy slides are numbered in title order only when the slide count matches', async () => {
  const first = {name:'НачалоПроекта', isTitle:true};
  const last = {name:'КонецПроекта', isTitle:true};
  for (const format of ['ppt', 'pps', 'pot']) {
    const {text} = await legacyText(format, presentation('', [first, last]));
    assert.equal(text, 'Слайд 1\nНачалоПроекта\n\nСлайд 2\nКонецПроекта');
  }
  const untitled = {name:'Текст без заголовка', isTitle:false};
  const {text} = await legacyText('ppt', presentation('', [first, untitled, last]));
  assert.match(text, /НачалоПроекта[\s\S]*Текст без заголовка[\s\S]*КонецПроекта/);
  assert.doesNotMatch(text, /Слайд 2\nКонецПроекта/);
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

test('long documents preserve the last words and links for downstream chunking', async () => {
  const prefix = 'x'.repeat(100_001);
  const doc = await legacyText('doc', word(false, 1_000_001));
  assert.equal(doc.text.length, 1_000_007);
  assert.ok(doc.text.endsWith('Привет'));
  const ppt = await legacyText('ppt', presentation(prefix));
  assert.ok(ppt.text.endsWith('План проекта https://example.test/plan'));
  assert.deepEqual(ppt.links, ['https://example.test/plan']);
  const rtf = await legacyText('rtf', bytes('{\\rtf1 ' + prefix + '\\par https://example.test/end}'));
  assert.equal(rtf.text, prefix + '\n\nhttps://example.test/end');
  assert.deepEqual(rtf.links, ['https://example.test/end']);
});

test('large spreadsheets keep repeated shared strings and enforce the expanded text budget', async () => {
  const value = 'a'.repeat(10_000);
  function repeated(count) {
    const book = utils.book_new();
    const rows = Array.from({length:count}, () => [value]);
    utils.book_append_sheet(book, utils.aoa_to_sheet(rows), 'Данные');
    return new Uint8Array(write(book, {type:'array', bookType:'xlsb', compression:true, bookSST:true}));
  }
  const parts = unzipSync(repeated(11));
  parts['xl/worksheets/unused.bin'] = new Uint8Array(12 * 1024 * 1024 + 1);
  const result = await legacyText('xlsb', zipSync(parts));
  assert.equal(result.text, 'Лист: Данные' + ('\n' + value).repeat(11));
  await assert.rejects(legacyText('xlsb', repeated(1001)), /10 000 000/);
});

test('refuses excessive Word and XLSB allocations before extraction', async () => {
  await assert.rejects(legacyText('doc', word(false, 0, 10_000_001)), /10 000 000/);
  const archive = zipSync({'xl/workbook.bin':new Uint8Array(1024)});
  // Declare a large inflated part without actually allocating a 64 MiB fixture.
  const view = new DataView(archive.buffer, archive.byteOffset, archive.byteLength);
  const directory = view.getUint32(archive.length - 6, true);
  view.setUint32(directory + 24, 64 * 1024 * 1024 + 1, true);
  await assert.rejects(legacyText('xlsb', archive), /64 МиБ/);
});

test('rejects mismatched files, macros, incomplete or empty documents', async () => {
  for (const format of ['doc','dot','ppt','pps','pot','xls','xlt','xlsb','rtf'])
    await assert.rejects(legacyText(format, bytes('fake document')), /формат/);
  await assert.rejects(legacyText('doc', word(true)), /макрос/);
  await assert.rejects(legacyText('xls', word()), /формат/);
  await assert.rejects(legacyText('xlsb', workbook('xlsx')), /формат/);
  await assert.rejects(legacyText('rtf', bytes('{\\rtf1 incomplete')), /формат/);
  await assert.rejects(legacyText('rtf', bytes('{\\rtf1 {\\pict\\pngblip 00000000}}')), /нет видимого текста/);
});
