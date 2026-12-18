// Worker-only readers. Parse supplied bytes, never render a document or open its links.
import {toMarkdown as readWord} from '@mdgate/doc';
import {toMarkdown as readPresentation} from '@mdgate/ppt';
import {toMarkdown as readRtf} from '@mdgate/rtf';
import {CompoundFile} from '@mdgate/containers';
import {parse_xlscfb, parse_zip, set_cptable, utils} from '@e965/xlsx';
import * as codepages from '@e965/xlsx/dist/cpexcel.full.mjs';
import {unzipSync} from 'fflate';

set_cptable(codepages); // BIFF5 workbooks can still use Windows-1251.
// This bounds extraction in the worker, independently of the model's chunk size.
const MAX_TEXT = 10_000_000;
const MAX_WORKBOOK_BYTES = 64 * 1024 * 1024;
export class LegacyError extends Error {}
function invalid() {
  throw new LegacyError('Не удалось прочитать документ. Проверьте формат файла и защиту паролем.');
}
function checkSize(size) {
  if (size > MAX_TEXT) throw new LegacyError('Текст документа превышает 10 000 000 знаков. Разделите документ.');
}
function collectUrls(text, links) {
  if (!text.includes(':')) return;
  for (const [url] of text.matchAll(/(?:https?:\/\/|mailto:)[^\s<>"`]+/gi))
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
  if (count < 0) invalid();
  checkSize(count);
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
    if (total > MAX_WORKBOOK_BYTES) throw new LegacyError('Данные таблицы XLSB после распаковки превышают 64 МиБ. Разделите документ.');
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
      checkSize(value.length);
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
  if (!line) return '';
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
  const visible = targets.size ? new Set() : links;
  collectUrls(value, visible);
  if (visible !== links) for (const url of visible) links.add(url);
  for (const target of targets) {
    links.add(target);
    if (!visible.has(target)) value += ' (' + target + ')';
  }
  return value;
}

function slideCount(ole) {
  // Only top-level SlideContainer records count. Masters and notes use other IDs.
  const stream = ole.readStream('PowerPoint Document');
  const records = new DataView(stream.buffer, stream.byteOffset, stream.byteLength);
  let count = 0;
  for (let offset = 0; offset < records.byteLength;) {
    if (offset + 8 > records.byteLength) return 0;
    if (records.getUint16(offset + 2, true) === 1006) count++;
    offset += 8 + records.getUint32(offset + 4, true);
    if (offset > records.byteLength) return 0;
  }
  return count;
}

function numberSlides(text, count) {
  if (!count || !text) return text;
  if (count === 1) return 'Слайд 1\n' + text.replace(/^## /, '');
  // mdgate flattens the deck. Avoid inventing slide numbers for untitled
  // slides, multiline titles or incremental saves with obsolete slide records.
  if (!text.startsWith('## ')) return text;
  let titles = 0;
  for (const _ of text.matchAll(/^## /gm)) if (++titles > count) return text;
  if (titles !== count) return text;
  let page = 0;
  return text.replace(/^## /gm, () => 'Слайд ' + (++page) + '\n');
}

async function richText(format, bytes, links) {
  const presentation = ['ppt','pps','pot'].includes(format);
  let text, slides = 0;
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
    } else if (presentation) {
      slides = slideCount(ole);
      text = await readPresentation(bytes);
    }
    else invalid();
  }
  // Avoid allocating separate arrays for every paragraph and every converted line.
  // mdgate emits speaker notes as block quotes and images as ![]() placeholders.
  text = text.trim();
  let result = '';
  for (let start = 0; start < text.length;) {
    const end = text.indexOf('\n', start);
    const line = text.slice(start, end === -1 ? text.length : end);
    start = end === -1 ? text.length : end + 1;
    if (presentation && line.startsWith('>')) continue;
    const value = visibleLine(line.replaceAll('![]()', ''), links);
    if (result) result += '\n';
    checkSize(result.length + value.length);
    result += value;
  }
  return numberSlides(result.trim(), slides);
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
