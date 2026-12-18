// Worker-only readers. Parse supplied bytes, never render a document or open its links.
import {toMarkdown as readWord} from '@mdgate/doc';
import {toMarkdown as readPresentation} from '@mdgate/ppt';
import {toMarkdown as readRtf} from '@mdgate/rtf';
import {CompoundFile} from '@mdgate/containers';
import {parse_xlscfb, parse_zip, set_cptable, utils} from '@e965/xlsx';
import * as codepages from '@e965/xlsx/dist/cpexcel.full.mjs';
import {unzipSync} from 'fflate';

set_cptable(codepages); // BIFF5 workbooks can still use Windows-1251.
const MAX_TEXT = 100_000;
export class LegacyError extends Error {}
function invalid() {
  throw new LegacyError('Не удалось прочитать документ. Проверьте формат файла и защиту паролем.');
}
function checkSize(size) {
  if (size > MAX_TEXT) throw new LegacyError('Общий объём документов превышает 100 000 знаков.');
}
function collectUrls(text, links) {
  for (const url of text.match(/(?:https?:\/\/|mailto:)[^\s<>"`]+/gi) || [])
    links.add(url.replace(/\)$/, ''));
}

function compound(bytes) {
  const ole = CompoundFile.open(bytes);
  if (ole.readRootStorage().some(({name}) => /^(?:VBA|Macros|_VBA_PROJECT_CUR|EncryptedPackage)$/i.test(name)))
    throw new LegacyError('Сохраните копию документа без макросов и защиты паролем.');
  return ole;
}

function checkWordSize(ole) {
  // The decoder allocates per-character arrays using the lengths in the FIB.
  // Refuse excessive declarations before allocation, including non-body stories.
  const stream = ole.readStream('WordDocument');
  if (!stream || stream.length < 32) invalid();
  const header = new DataView(stream.buffer, stream.byteOffset, stream.byteLength);
  const u32 = offset => header.getUint32(offset, true);
  const count = header.getUint16(0, true) === 0xa5dc || header.getUint16(2, true) < 193
    ? u32(28) - u32(24)
    : u32(76) + u32(80) + u32(84) + u32(88) + u32(92) + u32(96);
  if (count < 0 || count > 1_000_000) throw new LegacyError('Текст Word слишком велик или повреждён.');
}

// Give SheetJS only bounded workbook parts. Never inflate macros, media, embedded
// objects or data connections, even when they are present in an XLSB container.
function binaryWorkbook(bytes, options) {
  const names = new Set();
  let total = 0;
  const parts = unzipSync(bytes, {filter: part => {
    if (!/^(?:\[Content_Types\]\.xml|xl\/(?:workbook|styles|sharedStrings|metadata)\.bin|xl\/_rels\/workbook\.bin\.rels|xl\/persons\/person\.xml)$/.test(part.name)
      && !/^xl\/worksheets\/(?:[^/]+\.bin|_rels\/[^/]+\.bin\.rels)$/.test(part.name)) return false;
    if (names.has(part.name) || names.size >= 4096 || !Number.isSafeInteger(part.originalSize) ||
        part.originalSize < 0 || (!part.compression && part.size !== part.originalSize)) invalid();
    names.add(part.name);
    total += part.originalSize;
    if (total > 12 * 1024 * 1024) throw new LegacyError('Таблица XLSB слишком велика. Разделите документ.');
    return true;
  }});
  if (!parts['xl/workbook.bin'] || !parts['[Content_Types].xml']) invalid();
  const files = Object.fromEntries(Object.entries(parts).map(([name, content]) => [name, {name, content, type:2}]));
  const book = parse_zip({files}, options);
  if (book.bookType !== 'xlsb') invalid();
  return book;
}

function spreadsheet(format, bytes, links) {
  // Use only saved cell results. Load row/column visibility but no formulas or VBA.
  const options = {cellStyles:true, cellFormula:false, cellHTML:false, bookVBA:false};
  let book;
  if (format === 'xlsb') book = binaryWorkbook(bytes, options);
  else {
    const ole = compound(bytes);
    const cells = ole.readStream(ole.exists('Workbook') ? 'Workbook' : 'Book');
    book = parse_xlscfb(cells, {...options, type:'buffer'});
  }
  let text = '';
  for (const [index, name] of book.SheetNames.entries()) {
    if (book.Workbook?.Sheets?.[index]?.Hidden) continue;
    const sheet = book.Sheets[name];
    if (!sheet) invalid();
    if (sheet['!type']) continue;
    // Work from present cells, never expand a potentially enormous !ref range.
    const cells = [];
    let size = text.length;
    for (const ref of Object.keys(sheet)) {
      if (ref.startsWith('!')) continue;
      const {r, c} = utils.decode_cell(ref);
      if (sheet['!rows']?.[r]?.hidden || sheet['!cols']?.[c]?.hidden) continue;
      const cell = sheet[ref];
      let value = String(cell.w ?? cell.v ?? '');
      collectUrls(value, links);
      const target = cell.l?.Target;
      if (target && /^(?:https?:\/\/|mailto:)/i.test(target)) {
        links.add(target);
        if (!value.includes(target)) value += ' (' + target + ')';
      }
      if (!value.trim()) continue;
      size += value.length;
      checkSize(size);
      cells.push({r, c, value});
    }
    if (!cells.length) continue;
    collectUrls(name, links);
    text += (text ? '\n' : '') + 'Лист: ' + name;
    let row = -1, col = -1;
    for (const {r, c, value} of cells.sort((a,b) => a.r - b.r || a.c - b.c)) {
      if (row !== r) { text += '\n'; row = r; col = 0; }
      checkSize(text.length + c - col + value.length);
      text += '\t'.repeat(c - col) + value;
      col = c;
    }
  }
  return text;
}

function visibleLine(line, links) {
  // Keep the label in place even when a link covers only part of a name.
  const targets = new Set();
  let value = line.replace(/\[([^\[\]]*)\]\((?:<([^>]+)>|([^()\s]+))\)/g,
    (_, label, bracketed, plain) => {
      const target = bracketed || plain;
      if (/^(?:https?:\/\/|mailto:)/i.test(target)) targets.add(target);
      return label;
    });
  // Rejoin styled fragments of emails/names while preserving literal asterisks.
  value = value.replace(/(?<!\\)(\*{1,3}|~~)(?=\S)([^*~]+?)(?<!\s)\1/g, '$2').replace(/\\([*~])/g, '$1');
  collectUrls(value, links);
  for (const target of targets) {
    links.add(target);
    if (!value.includes(target)) value += ' (' + target + ')';
  }
  return value;
}

async function richText(format, bytes, links) {
  let text;
  if (format === 'rtf') {
    let start = 0, end = bytes.length;
    while (start < end && [9, 10, 13, 32].includes(bytes[start])) start++;
    while (end > start && [0, 9, 10, 13, 32].includes(bytes[end-1])) end--;
    if (bytes[end-1] !== 125) invalid();
    text = await readRtf(bytes.subarray(start, end));
  } else {
    const ole = compound(bytes);
    if (format === 'doc' || format === 'dot') {
      checkWordSize(ole);
      text = await readWord(bytes);
    } else if (['ppt','pps','pot'].includes(format)) {
      // mdgate emits speaker notes as Markdown block quotes.
      text = (await readPresentation(bytes)).split('\n').filter(line => !line.startsWith('>')).join('\n');
    } else invalid();
  }
  return text.replaceAll('![]()', '').trim().split('\n').map(line => visibleLine(line, links)).join('\n');
}

export async function legacyText(format, bytes) {
  try {
    const links = new Set();
    const text = ['xls','xlt','xlsb'].includes(format)
      ? spreadsheet(format, bytes, links) : await richText(format, bytes, links);
    if (!text.trim()) throw new LegacyError('В документе нет видимого текста для анализа.');
    checkSize(text.length);
    return {text, links:[...links]};
  } catch (error) {
    if (error instanceof LegacyError) throw error;
    // Library errors can contain source data. Keep them out of the UI and logs.
    invalid();
  }
}
