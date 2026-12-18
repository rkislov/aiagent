// Read document data only. No rendering, formula execution, external parts or network.
import {unzipSync} from 'fflate';

// Per-file expansion guards, independent of the model's per-request chunk size.
const MAX_XML = 64 * 1024 * 1024;
const MAX_TEXT = 10_000_000;
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const STRICT_REL = 'http://purl.oclc.org/ooxml/officeDocument/relationships';
const odf = group => 'urn:oasis:names:tc:opendocument:xmlns:' + group + ':1.0';
const OFFICE = odf('office'), TEXT = odf('text'), TABLE = odf('table');
const XLINK = 'http://www.w3.org/1999/xlink';
const ODF_BODIES = {
  odt:'text', ott:'text', fodt:'text',
  ods:'spreadsheet', ots:'spreadsheet', fods:'spreadsheet',
  odp:'presentation', otp:'presentation', fodp:'presentation',
};

class OfficeError extends Error {}
function invalid() { throw new OfficeError('Не удалось прочитать структуру документа. Проверьте формат и защиту файла.'); }
function checkSize(size) {
  if (!Number.isSafeInteger(size) || size > MAX_TEXT) throw new OfficeError('Текст файла превышает 10 000 000 знаков. Разделите документ.');
}
function checkXml(size) {
  if (size > MAX_XML) throw new OfficeError('Размер XML документа превышает 64 МиБ. Разделите документ.');
}

function xml(bytes) {
  if (!bytes?.length) invalid();
  checkXml(bytes.length);
  const encoding = bytes[0] === 255 && bytes[1] === 254 ? 'utf-16le'
    : bytes[0] === 254 && bytes[1] === 255 ? 'utf-16be' : 'utf-8';
  const source = new TextDecoder(encoding, {fatal:true}).decode(bytes);
  if (/<!DOCTYPE|<!ENTITY/i.test(source)) throw new OfficeError('Внешние описания и сущности XML не поддерживаются.');
  const doc = new DOMParser().parseFromString(source, 'application/xml');
  if (!doc.documentElement || doc.getElementsByTagNameNS('*', 'parsererror').length) invalid();
  return doc.documentElement;
}

// Exclude media, notes, embeddings, macros, and unrelated XML before inflation.
function unpack(bytes, allowed) {
  const sizes = new Map();
  let total = 0;
  const parts = unzipSync(bytes, {filter: part => {
    if (!allowed.test(part.name)) return false;
    if (sizes.has(part.name) || sizes.size >= 4096) invalid();
    sizes.set(part.name, part.originalSize);
    if (!Number.isSafeInteger(part.originalSize) || part.originalSize < 0 ||
        (!part.compression && part.size !== part.originalSize)) invalid();
    total += part.originalSize;
    checkXml(total);
    return true;
  }});
  for (const [name, size] of sizes) if (parts[name]?.length !== size) invalid();
  return parts;
}

const elements = (node, name) => Array.from(node.getElementsByTagNameNS('*', name));
function children(node, name) {
  const result = [];
  for (let el = node?.firstChild; el; el = el.nextSibling) {
    if (el.nodeType === 1 && (!name || el.localName === name)) result.push(el);
  }
  return result;
}
const first = (node, name) => children(node, name)[0];
const relId = node => node.getAttributeNS(REL, 'id') || node.getAttributeNS(STRICT_REL, 'id');
const yes = value => /^(?:1|true|on)$/i.test(value);
const no = value => /^(?:0|false|off)$/i.test(value);

function relationships(parts, owner) {
  const path = owner.replace(/([^/]+)$/, '_rels/$1.rels');
  const rels = new Map();
  if (parts[path]) {
    for (const rel of children(xml(parts[path]), 'Relationship')) {
      const id = rel.getAttribute('Id'), target = rel.getAttribute('Target')?.trim();
      if (!id || !target || rels.has(id)) invalid();
      if (rel.getAttribute('Type')?.endsWith('/hyperlink')) {
        rels.set(id, {link:target});
      } else if (rel.getAttribute('TargetMode') !== 'External' && !/[:\\]|^\/\//.test(target)) {
        // Resolve package-relative names only against the in-memory whitelist.
        const name = new URL(target, 'https://package.invalid/' + owner).pathname.slice(1);
        rels.set(id, {name});
      }
    }
  }
  return rels;
}

function output() {
  const links = new Set();
  let text = '', heading = '', expanded = 0;
  return {
    heading(label) { heading = label; },
    line(value, count = 1) {
      if (!value.trim()) return;
      const prefix = (text ? '\n' : '') + (heading ? heading + '\n' : '');
      checkSize(text.length + prefix.length + (value.length + 1) * count - 1);
      text += prefix + value + (count > 1 ? ('\n' + value).repeat(count - 1) : '');
      heading = '';
    },
    withLinks(value, targets) {
      // Keep runs of a name or email together, append hidden destinations afterwards.
      // Include whitespace-only runs and reused strings in the expansion guard,
      // even when an empty row would otherwise be discarded before line().
      expanded += value.length;
      checkSize(expanded);
      for (const [url] of value.matchAll(/(?:https?:\/\/|mailto:)[^\s<>"«»]+/gi)) {
        let end = url.length;
        while (end && ').,'.includes(url[end - 1])) end--;
        links.add(url.slice(0, end));
      }
      for (const target of targets) {
        if (!target) continue;
        links.add(target);
        if (!value.includes(target)) {
          checkSize(value.length + target.length + 3);
          value += ' (' + target + ')';
        }
      }
      return value;
    },
    result() {
      if (!text.trim()) throw new OfficeError('В документе нет видимого текста для анализа.');
      return {text, links:[...links]};
    },
  };
}

// Preserve empty columns between values but never expand trailing blank ranges.
function tableRow() {
  let line = '', gaps = 0;
  return {
    cell(value, count = 1) {
      if (!value) { gaps += count; return; }
      const tabs = gaps + (line ? 1 : 0);
      checkSize(line.length + tabs + (value.length + 1) * count - 1);
      line += '\t'.repeat(tabs) + value + (count > 1 ? ('\t' + value).repeat(count - 1) : '');
      gaps = 0;
    },
    value: () => line,
  };
}

function richText(node) {
  if (!node) invalid();
  return children(node).map(child => child.localName === 't' ? child.textContent
    : child.localName === 'r' ? first(child, 't')?.textContent || '' : '').join('');
}

// Excel serial dates depend on the workbook's epoch. Use unambiguous ISO dates
// for common styles and retain the original value for unknown numeric formats.
function numberFormatter(book, styles) {
  if (!styles) return value => value;
  const root = xml(styles);
  const custom = new Map(children(first(root, 'numFmts'), 'numFmt')
    .map(el => [el.getAttribute('numFmtId'), el.getAttribute('formatCode')]));
  const formats = children(first(root, 'cellXfs'), 'xf').map(el => {
    const id = el.getAttribute('numFmtId');
    const raw = custom.get(id) || '';
    if (/\[[hms]+\]/i.test(raw)) return ''; // elapsed durations, not calendar times
    const pattern = raw.replace(/"[^"]*"|\[[^\]]*\]|\\./g, '').split(';')[0];
    if (/^(9|10)$/.test(id) || pattern.includes('%')) return 'percent';
    const date = /^(14|15|16|17|22)$/.test(id) || /[dy]/i.test(pattern);
    const time = /^(18|19|20|21|22|45|47)$/.test(id) || /[hs]/i.test(pattern);
    return date ? (time ? 'datetime' : 'date') : time ? 'time' : '';
  });
  const macEpoch = yes(first(book, 'workbookPr')?.getAttribute('date1904'));
  return (value, style) => {
    const format = formats[style], n = Number(value);
    if (!format || !value || !Number.isFinite(n)) return value;
    if (format === 'percent') return Number((n * 100).toPrecision(15)) + '%';
    if (n < 0 || n >= 2958466 || (!macEpoch && Math.floor(n) === 60)) return value;
    const base = macEpoch ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, n < 60 ? 31 : 30);
    const iso = new Date(base + Math.round(n * 86400000)).toISOString();
    return format === 'date' ? iso.slice(0, 10) : format === 'time' ? iso.slice(11, 19) : iso.slice(0, 19).replace('T', ' ');
  };
}

function cellValue(cell, strings, number) {
  const value = first(cell, 'v')?.textContent || '';
  switch (cell.getAttribute('t')) {
    case 's':
      if (!/^\d+$/.test(value) || strings[Number(value)] == null) invalid();
      return strings[Number(value)];
    case 'inlineStr': return richText(first(cell, 'is'));
    case 'b': return value ? (yes(value) ? 'TRUE' : 'FALSE') : '';
    case 'n': case null: case '': return number(value, cell.getAttribute('s') || 0);
    default: return value; // Only cached values for formula cells.
  }
}

function column(ref) {
  const letters = /^([A-Z]{1,3})[1-9]\d*$/i.exec(ref)?.[1];
  if (!letters) invalid();
  return [...letters.toUpperCase()].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0);
}

function workbook(bytes, out) {
  const parts = unpack(bytes, /^xl\/(?:workbook\.xml|_rels\/workbook\.xml\.rels|sharedStrings\.xml|styles\.xml|worksheets\/(?:[^/]+\.xml|_rels\/[^/]+\.xml\.rels))$/);
  const book = xml(parts['xl/workbook.xml']);
  const sheets = relationships(parts, 'xl/workbook.xml');
  const number = numberFormatter(book, parts['xl/styles.xml']);
  const strings = parts['xl/sharedStrings.xml'] ? children(xml(parts['xl/sharedStrings.xml']), 'si').map(richText) : [];
  const visited = new Set();
  for (const sheet of children(first(book, 'sheets'), 'sheet')) {
    if (/^(hidden|veryHidden)$/i.test(sheet.getAttribute('state'))) continue;
    const name = sheets.get(relId(sheet))?.name;
    if (name?.startsWith('xl/chartsheets/')) continue;
    if (!name?.startsWith('xl/worksheets/') || visited.has(name)) invalid();
    visited.add(name);
    const root = xml(parts[name]), rels = relationships(parts, name);
    out.heading('Лист: ' + sheet.getAttribute('name'));
    // Prefix counts keep sparse rows cheap even when the last Excel column is used.
    const hidden = new Uint16Array(16385);
    for (const col of children(first(root, 'cols'), 'col')) {
      if (yes(col.getAttribute('hidden'))) hidden.fill(1, Number(col.getAttribute('min')), Number(col.getAttribute('max')) + 1);
    }
    for (let i = 1; i < hidden.length; i++) hidden[i] += hidden[i - 1];
    const links = new Map();
    for (const link of children(first(root, 'hyperlinks'), 'hyperlink')) {
      const target = rels.get(relId(link))?.link;
      if (target) links.set(link.getAttribute('ref')?.split(':')[0], target);
    }
    for (const row of children(first(root, 'sheetData'), 'row')) {
      if (yes(row.getAttribute('hidden'))) continue;
      const data = tableRow();
      let cursor = 0;
      for (const cell of children(row, 'c')) {
        const ref = cell.getAttribute('r');
        const index = ref ? column(ref) : cursor + 1;
        if (index <= cursor || index > 16384) invalid();
        data.cell('', index - cursor - 1 - (hidden[index - 1] - hidden[cursor]));
        cursor = index;
        if (hidden[index] !== hidden[index - 1]) continue;
        data.cell(out.withLinks(cellValue(cell, strings, number), [links.get(ref)]));
      }
      out.line(data.value());
    }
  }
}

function walk(node, visit, depth = 0) {
  if (depth > 128) invalid();
  if (visit(node) === false) return;
  for (let child = node.firstChild; child; child = child.nextSibling) walk(child, visit, depth + 1);
}

// A cell can contain many paragraphs, each with a large shared hyperlink or
// repeated space run. Check before joining to avoid expanding unbounded text.
function cellParagraphs(cell, paragraph, ignore = () => false) {
  let value = '';
  walk(cell, part => {
    if (ignore(part)) return false;
    if (part.localName === 'p' || part.localName === 'h') {
      const line = paragraph(part);
      checkSize(value.length + (value ? 1 : 0) + line.length);
      value += (value ? ' ' : '') + line;
      return false;
    }
  });
  return value.trim();
}

function slideText(slide, rels, out) {
  function paragraph(node) {
    const targets = new Set();
    let value = '';
    walk(node, el => {
      if (el.localName === 't') value += el.textContent;
      if (el.localName === 'br') value += '\n';
      if (el.localName === 'hlinkClick' || el.localName === 'hlinkMouseOver') targets.add(rels.get(relId(el))?.link);
    });
    return out.withLinks(value, targets);
  }
  walk(slide, el => {
    if (el.nodeType !== 1 || el.localName === 'extLst') return false;
    const props = children(el).find(child => /^nv\w+Pr$/.test(child.localName));
    if (yes(first(props, 'cNvPr')?.getAttribute('hidden'))) return false;
    if (el.localName === 'cNvPr') {
      const links = children(el).filter(child => ['hlinkClick', 'hlinkHover'].includes(child.localName));
      if (links.length) out.line(out.withLinks('', links.map(link => rels.get(relId(link))?.link)).trim());
      return false;
    }
    if (el.localName === 'p') {
      out.line(paragraph(el));
      return false;
    }
    if (el.localName === 'tr') {
      const row = tableRow();
      for (const cell of children(el, 'tc')) row.cell(cellParagraphs(cell, paragraph));
      out.line(row.value());
      return false;
    }
  });
}

// Both extraction and editing follow the actual order in p:sldIdLst.
export function presentationPages(bytes, edit = false) {
  const allowed = /^ppt\/(?:presentation\.xml|_rels\/presentation\.xml\.rels|slides\/(?:[^/]+\.xml|_rels\/[^/]+\.xml\.rels))$/;
  const parts = unpack(bytes, edit ? {test:name => allowed.test(name) ||
    /^(?:\[Content_Types\]\.xml|ppt\/notesSlides\/(?:[^/]+\.xml|_rels\/[^/]+\.xml\.rels))$/.test(name)} : allowed);
  const deck = xml(parts['ppt/presentation.xml']);
  const slides = relationships(parts, 'ppt/presentation.xml');
  const visited = new Set();
  const pages = children(first(deck, 'sldIdLst'), 'sldId').map(item => {
    const name = slides.get(relId(item))?.name;
    if (!name?.startsWith('ppt/slides/') || visited.has(name)) invalid();
    visited.add(name);
    return name;
  });
  return {parts, pages};
}

export {xml as readOfficeXml, children, first, walk, relationships};

function presentation(bytes, out) {
  const {parts, pages} = presentationPages(bytes);
  for (const [index, name] of pages.entries()) {
    const slide = xml(parts[name]);
    if (no(slide.getAttribute('show'))) continue;
    out.heading('Слайд ' + (index + 1));
    slideText(slide, relationships(parts, name), out);
  }
}

function repeats(node, ns, attr) {
  const count = Number(node.getAttributeNS(ns, attr) || 1);
  if (!Number.isSafeInteger(count) || count < 1) invalid();
  return count;
}

function ignored(node) {
  if (node.nodeType !== 1) return false;
  return ['annotation', 'tracked-changes', 'deletion', 'notes', 'scripts', 'binary-data', 'hidden-text', 'hidden-paragraph'].includes(node.localName)
    || node.getAttributeNS(TEXT, 'display') === 'none'
    || node.getAttributeNS(odf('drawing'), 'display') === 'none'
    || node.getAttributeNS(odf('presentation'), 'visibility') === 'hidden'
    || no(node.getAttributeNS(TABLE, 'display'))
    || /^(collapse|filter)$/.test(node.getAttributeNS(TABLE, 'visibility'));
}

function odfParagraph(node, out) {
  let value = '';
  const targets = new Set();
  walk(node, el => {
    if (ignored(el)) return false;
    if (el.nodeType === 3 || el.nodeType === 4) value += el.nodeValue;
    if (el.localName === 's') {
      const count = repeats(el, TEXT, 'c');
      checkSize(value.length + count);
      value += ' '.repeat(count);
    }
    if (el.localName === 'tab') value += '\t';
    if (el.localName === 'line-break') value += '\n';
    if (el.localName === 'a') targets.add(el.getAttributeNS(XLINK, 'href')?.trim());
  });
  return out.withLinks(value, targets);
}

function hiddenColumns(table) {
  let position = 0;
  const hidden = [];
  walk(table, node => {
    if (node !== table && !['table-columns','table-header-columns','table-column-group','table-column'].includes(node.localName)) return false;
    if (node.localName === 'table-column') {
      const end = position + repeats(node, TABLE, 'number-columns-repeated');
      if (ignored(node)) hidden.push([position, end]);
      position = end;
    }
  });
  return hidden;
}

function odfRow(el, hidden, out) {
  const row = tableRow();
  let column = 0, range = 0;
  for (const cell of children(el)) {
    if (!['table-cell', 'covered-table-cell'].includes(cell.localName)) continue;
    let count = repeats(cell, TABLE, 'number-columns-repeated');
    const end = column + count;
    while (range < hidden.length && hidden[range][0] < end) {
      const [from, to] = hidden[range];
      count -= Math.min(end, to) - Math.max(column, from);
      if (to > end) break;
      range++;
    }
    column = end;
    if (!count || ignored(cell)) continue;
    const value = cellParagraphs(cell, part => odfParagraph(part, out), ignored) ||
      ['string-value', 'value', 'date-value', 'boolean-value', 'time-value']
      .map(key => cell.getAttributeNS(OFFICE, key)).find(Boolean);
    row.cell(value, count);
  }
  out.line(row.value(), repeats(el, TABLE, 'number-rows-repeated'));
}

function openDocument(format, bytes, out) {
  const root = xml(format.startsWith('f') ? bytes : unpack(bytes, /^content\.xml$/)['content.xml']);
  const body = first(first(root, 'body'), ODF_BODIES[format]);
  if (body?.namespaceURI !== OFFICE) invalid();
  const hiddenStyles = new Set(elements(root, 'style')
    .filter(style => no(first(style, 'table-properties')?.getAttributeNS(TABLE, 'display')))
    .map(style => style.getAttributeNS(odf('style'), 'name')).filter(Boolean));
  let page = 0, hidden = [];
  walk(body, el => {
    if (el.nodeType !== 1) return false;
    if (el.localName === 'page') page++;
    if (ignored(el)) return false;
    if (el.localName === 'page') out.heading('Слайд ' + page);
    if (el.localName === 'table') {
      if (hiddenStyles.has(el.getAttributeNS(TABLE, 'style-name'))) return false;
      hidden = hiddenColumns(el);
      if (body.localName === 'spreadsheet') out.heading('Лист: ' + (el.getAttributeNS(TABLE, 'name') || ''));
    }
    if (el.localName === 'table-row') {
      odfRow(el, hidden, out);
      return false;
    }
    if (el.localName === 'p' || el.localName === 'h') {
      out.line(odfParagraph(el, out));
      return false;
    }
  });
}

export function officeText(format, bytes) {
  const out = output();
  try {
    if (format === 'xlsx' || format === 'xltx') workbook(bytes, out);
    else if (['pptx', 'ppsx', 'potx'].includes(format)) presentation(bytes, out);
    else if (Object.prototype.hasOwnProperty.call(ODF_BODIES, format)) openDocument(format, bytes, out);
    else throw new OfficeError('Формат документа не поддерживается.');
    return out.result();
  } catch (error) {
    if (error instanceof OfficeError) throw error;
    invalid();
  }
}
