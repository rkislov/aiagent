import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser} from '@xmldom/xmldom';
import {strToU8, zipSync} from 'fflate';
import {officeText} from './private-office.js';

globalThis.DOMParser = DOMParser;
const zip = parts => zipSync(Object.fromEntries(Object.entries(parts).map(([k, v]) => [k, strToU8(v)])));
const rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const rels = rows => '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
  rows.map(([id, type, target]) => '<Relationship Id="' + id + '" Type="' + rel + '/' + type +
    '" Target="' + target + '"' + (type === 'hyperlink' ? ' TargetMode="External"' : '') + '/>').join('') + '</Relationships>';
const secret = 'https://private.invalid/document?key=42';
const xNs = ' xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="' + rel + '"';
const sheet = content => '<worksheet' + xNs + '>' + content + '</worksheet>';
function spreadsheet(cells) {
  return zip({
    'xl/workbook.xml':'<workbook' + xNs + '><sheets><sheet name="Итог" r:id="b"/><sheet name="Скрыт" state="veryHidden" r:id="c"/><sheet name="Данные" r:id="a"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels':rels([['a','worksheet','/xl/worksheets/sheet1.xml'], ['b','worksheet','worksheets/sheet2.xml'], ['c','worksheet','worksheets/sheet3.xml']]),
    'xl/sharedStrings.xml':'<sst' + xNs + '><si><r><t>до</t></r><r><t>говор</t></r><rPh><t>скрыто</t></rPh></si></sst>',
    'xl/styles.xml':'<styleSheet' + xNs + '><numFmts><numFmt numFmtId="164" formatCode="yyyy-mm-dd h:mm:ss"/></numFmts>' +
      '<cellXfs><xf numFmtId="0"/><xf numFmtId="10"/><xf numFmtId="164"/></cellXfs></styleSheet>',
    'xl/worksheets/sheet1.xml':sheet('<sheetData><row><c r="A1" t="inlineStr"><is><t>Ячейка</t></is></c><c r="C1" t="b"><v>1</v></c></row></sheetData>'),
    'xl/worksheets/sheet2.xml':sheet('<cols><col min="2" max="2" hidden="1"/></cols><sheetData>' + cells +
      '</sheetData><hyperlinks><hyperlink ref="A1" r:id="h"/><hyperlink ref="B1" r:id="x"/></hyperlinks>'),
    'xl/worksheets/_rels/sheet2.xml.rels':rels([['h','hyperlink',secret], ['x','hyperlink','mailto:hidden@example.org']]),
    'xl/worksheets/sheet3.xml':sheet('<sheetData><row><c t="str"><v>Скрыто</v></c></row></sheetData>'),
  });
}

test('XLSX/XLTX preserve worksheet order, visible data, sparse cells, cached values and links', () => {
  const file = spreadsheet('<row><c r="A1" t="s"><v>0</v></c><c r="B1" t="str"><v>Скрыто</v></c><c r="C1"><f>SUM(6,7)</f><v>13</v></c></row>' +
    '<row hidden="1"><c r="A2"><v>999</v></c></row>');
  for (const format of ['xlsx','xltx']) {
    assert.deepEqual(officeText(format, file), {
      text:'Лист: Итог\nдоговор (' + secret + ')\t13\nЛист: Данные\nЯчейка\t\tTRUE',
      links:[secret],
    });
  }
});

test('XLSX uses date and percent formatting instead of exposing serial numbers', () => {
  const file = spreadsheet('<row><c r="A2" s="1"><v>0.075</v></c><c r="C2" t="n" s="2"><v>46023.5</v></c></row>');
  assert.match(officeText('xlsx', file).text, /7\.5%\t2026-01-01 12:00:00/);
});

test('PPTX/PPSX/POTX use presentation order and skip hidden slides, shapes and presenter notes', () => {
  const slide = (content, show = '1') => '<p:sld xmlns:p="urn:p" xmlns:a="urn:a" xmlns:r="' + rel +
    '" show="' + show + '"><p:cSld><p:spTree>' + content + '</p:spTree></p:cSld></p:sld>';
  const paragraph = text => '<a:p><a:r><a:t>' + text + '</a:t></a:r></a:p>';
  const file = zip({
    'ppt/presentation.xml':'<p:presentation xmlns:p="urn:p" xmlns:r="' + rel + '"><p:sldIdLst><p:sldId r:id="b"/><p:sldId r:id="c"/><p:sldId r:id="a"/></p:sldIdLst></p:presentation>',
    'ppt/_rels/presentation.xml.rels':rels([['a','slide','slides/slide1.xml'],['b','slide','/ppt/slides/slide2.xml'],['c','slide','slides/slide3.xml']]),
    'ppt/slides/slide1.xml':slide('<a:tbl><a:tr><a:tc>' + paragraph('Сумма') + '</a:tc><a:tc>' + paragraph('42') + '</a:tc></a:tr></a:tbl>'),
    'ppt/slides/slide2.xml':slide('<p:sp><p:nvSpPr><p:cNvPr hidden="1"/></p:nvSpPr>' + paragraph('Скрыто') +
      '</p:sp><a:p><a:r><a:rPr><a:hlinkClick r:id="h"/></a:rPr><a:t>user@</a:t></a:r><a:r><a:t>mail.test</a:t></a:r></a:p>'),
    'ppt/slides/_rels/slide2.xml.rels':rels([['h','hyperlink',secret]]),
    'ppt/slides/slide3.xml':slide(paragraph('Скрыто'),'0'),
    'ppt/notesSlides/notesSlide1.xml':slide(paragraph('Заметка')),
  });
  for (const format of ['pptx','ppsx','potx']) {
    assert.deepEqual(officeText(format, file), {text:'Слайд 1\nuser@mail.test (' + secret + ')\nСлайд 3\nСумма\t42', links:[secret]});
  }
});

function documentXml(type, content, flat = true) {
  const root = flat ? 'document' : 'document-content';
  const namespaces = ['office','text','table','draw','presentation'].map(x =>
    'xmlns:' + x + '="urn:oasis:names:tc:opendocument:xmlns:' + x + ':1.0"').join(' ');
  return '<office:' + root + ' ' + namespaces + ' xmlns:xlink="http://www.w3.org/1999/xlink"><office:body><office:' + type +
    '>' + content + '</office:' + type + '></office:body></office:' + root + '>';
}
function open(format, type, content) {
  const flat = format.startsWith('f');
  const xml = documentXml(type, content, flat);
  return officeText(format, flat ? strToU8(xml) : zip({'content.xml':xml}));
}

test('ODT/OTT/FODT read paragraphs, headings and inline links, not comments or revisions', () => {
  const content = '<text:tracked-changes><text:p>Удалено</text:p></text:tracked-changes><text:h>Заголовок</text:h>' +
    '<text:p><text:a xlink:href="' + secret + '">Дого</text:a>вор<text:tab/>А<text:s text:c="2"/>Б<text:line-break/>В' +
    '<office:annotation><text:p>Комментарий</text:p></office:annotation></text:p>';
  for (const format of ['odt','ott','fodt']) {
    assert.deepEqual(open(format, 'text', content), {text:'Заголовок\nДоговор\tА  Б\nВ (' + secret + ')', links:[secret]});
  }
});

test('ODS/OTS/FODS preserve typed values and repeats while omitting hidden rows and trailing blanks', () => {
  const content = '<table:table table:name="Расчёт"><table:table-row table:number-rows-repeated="2">' +
    '<table:table-cell office:value="12.5" table:number-columns-repeated="2"/><table:table-cell office:date-value="2026-10-10"/>' +
    '<table:table-cell table:number-columns-repeated="16000"/></table:table-row>' +
    '<table:table-row table:visibility="collapse"><table:table-cell office:value="1111"/></table:table-row>' +
    '<table:table-row table:number-rows-repeated="1000000"><table:table-cell/></table:table-row></table:table>';
  for (const format of ['ods','ots','fods']) {
    assert.deepEqual(open(format, 'spreadsheet', content), {text:'Лист: Расчёт\n12.5\t12.5\t2026-10-10\n12.5\t12.5\t2026-10-10', links:[]});
  }
});

test('ODP/OTP/FODP skip hidden pages and presentation notes', () => {
  const content = '<draw:page presentation:visibility="hidden"><text:p>Не показывать</text:p></draw:page>' +
    '<draw:page><text:p>План</text:p><presentation:notes><text:p>Заметка</text:p></presentation:notes></draw:page>';
  for (const format of ['odp','otp','fodp']) assert.deepEqual(open(format, 'presentation', content), {text:'Слайд 2\nПлан', links:[]});
});

test('ODS ignores hidden repeated columns and their private links', () => {
  const content = '<table:table table:name="Лист"><table:table-column/><table:table-column table:visibility="collapse" table:number-columns-repeated="2"/>' +
    '<table:table-row><table:table-cell office:value="1" table:number-columns-repeated="2"/>' +
    '<table:table-cell><text:p><text:a xlink:href="' + secret + '">Скрыто</text:a></text:p></table:table-cell>' +
    '<table:table-cell office:value="4"/></table:table-row></table:table>';
  assert.deepEqual(open('ods', 'spreadsheet', content), {text:'Лист: Лист\n1\t4', links:[]});
});

test('Office and OpenDocument preserve text and links past the first 100,000 characters for chunking', () => {
  const paragraph = 'Данные '.repeat(4000);
  const expected = Array(4).fill(paragraph).join('\n') + '\nКонец (' + secret + ')';
  const content = ('<text:p>' + paragraph + '</text:p>').repeat(4) +
    '<text:p><text:a xlink:href="' + secret + '">Конец</text:a></text:p>';
  for (const format of ['odt','fodt']) {
    assert.deepEqual(open(format, 'text', content), {text:expected, links:[secret]});
  }
  const xlsx = spreadsheet(('<row><c t="str"><v>' + paragraph + '</v></c></row>').repeat(4) +
    '<row><c t="str"><v>Конец ' + secret + '</v></c></row>');
  const {text, links} = officeText('xlsx', xlsx);
  assert.ok(text.indexOf('Конец') > 100_000);
  assert.ok(text.endsWith('Лист: Данные\nЯчейка\t\tTRUE'));
  assert.deepEqual(links, [secret]);
  const pptx = zip({
    'ppt/presentation.xml':'<p:presentation xmlns:p="urn:p" xmlns:r="' + rel + '"><p:sldIdLst><p:sldId r:id="a"/></p:sldIdLst></p:presentation>',
    'ppt/_rels/presentation.xml.rels':rels([['a','slide','slides/slide1.xml']]),
    'ppt/slides/slide1.xml':'<p:sld xmlns:p="urn:p" xmlns:a="urn:a" xmlns:r="' + rel + '">' +
      ('<a:p><a:r><a:t>' + paragraph + '</a:t></a:r></a:p>').repeat(4) +
      '<a:p><a:r><a:rPr><a:hlinkClick r:id="h"/></a:rPr><a:t>Конец</a:t></a:r></a:p></p:sld>',
    'ppt/slides/_rels/slide1.xml.rels':rels([['h','hyperlink',secret]]),
  });
  assert.deepEqual(officeText('pptx', pptx), {text:'Слайд 1\n' + expected, links:[secret]});
});

test('OpenDocument checks the 10M expansion boundary before repeating text, rows or columns', () => {
  const atLimit = open('odt','text','<text:p>А<text:s text:c="9999998"/>Б</text:p>').text;
  assert.equal(atLimit.length, 10_000_000);
  assert.ok(atLimit.endsWith('Б'));
  assert.throws(() => open('odt','text','<text:p>А<text:s text:c="9999999"/>Б</text:p>'), /10 000 000/);
  assert.throws(() => open('fodt','text','<text:p><text:s text:c="1000000000"/></text:p>'), /10 000 000/);
  assert.throws(() => open('odt','text','<text:p><text:s text:c="5000001"/></text:p>'.repeat(2)), /10 000 000/);
  assert.throws(() => open('ods','spreadsheet','<table:table-row table:number-rows-repeated="1000000000"><table:table-cell office:value="1"/></table:table-row>'), /10 000 000/);
  assert.throws(() => open('ods','spreadsheet','<table:table-row><table:table-cell office:value="1" table:number-columns-repeated="1000000000"/></table:table-row>'), /10 000 000/);
  const row = '<table:table-row table:number-rows-repeated="500001"><table:table-cell office:value="123456789"/></table:table-row>';
  assert.throws(() => open('ods', 'spreadsheet', row.repeat(2)), /10 000 000/);
});

test('Office readers handle XML beyond 12 MiB and preflight the 64 MiB total before inflation', () => {
  const limit = 64 * 1024 * 1024;
  const body = '<office:binary-data>' + 'A'.repeat(12 * 1024 * 1024) + '</office:binary-data><text:p>После рисунка</text:p>';
  assert.equal(open('odt','text',body).text, 'После рисунка');
  assert.throws(() => officeText('fodt', new Uint8Array(limit + 1)), /64 МиБ/);
  // Declare a large second XML part in the central directory without allocating
  // a huge ZIP fixture or deflating tens of megabytes for each test run.
  const packed = zip({'xl/workbook.xml':'<workbook/>', 'xl/sharedStrings.xml':'<sst/>'});
  const view = new DataView(packed.buffer,packed.byteOffset,packed.byteLength);
  const first = view.getUint32(packed.length - 6, true);
  const second = first + 46 + view.getUint16(first + 28, true);
  assert.equal(view.getUint32(second, true), 0x02014b50);
  view.setUint32(second + 24, limit, true);
  assert.throws(() => officeText('xlsx', packed), /64 МиБ/);
});

test('Invalid structures, binary files and external entities fail locally with safe messages', () => {
  assert.throws(() => officeText('xlsx', strToU8('not a zip')), /структуру/);
  assert.throws(() => officeText('fodt', strToU8('<!DOCTYPE doc SYSTEM "https://private.invalid"><doc/>')), /XML/);
  assert.throws(() => open('odt','spreadsheet','<text:p>data</text:p>'), /структуру/);
  assert.throws(() => open('fodt','text','<text:p/>'), /нет видимого текста/);
  assert.throws(() => officeText('xlsx', spreadsheet('<row><c t="s"><v>100</v></c></row>')), /структуру/);
});
