import {open} from 'node:fs/promises';
import {basename, extname} from 'node:path';
import {strFromU8, unzipSync, zipSync} from 'fflate';
import {SaxesParser} from 'saxes';
import {exportWord as createWord} from './word-export.mjs';

const MAX_FILE = 30 * 1024 * 1024;
const MAX_XML = 12 * 1024 * 1024;
const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const PARTS = /^word\/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$/;

function wordText(source) {
  const parser = new SaxesParser({xmlns: true});
  const pieces = [];
  let reading = false;
  parser.on('doctype', () => { throw new Error('В Word-файле обнаружено внешнее описание XML.'); });
  parser.on('opentag', tag => {
    if (tag.uri !== WORD_NS) return;
    if (tag.local === 't') reading = true;
    if (tag.local === 'tab') pieces.push('\t');
    if (tag.local === 'br' || tag.local === 'cr') pieces.push('\n');
  });
  parser.on('text', text => { if (reading) pieces.push(text); });
  parser.on('closetag', tag => {
    if (tag.uri !== WORD_NS) return;
    if (tag.local === 't') reading = false;
    if (tag.local === 'p') pieces.push('\n');
  });
  parser.write(source).close();
  return pieces.join('').trim();
}

function readWord(buffer) {
  let total = 0;
  const parts = unzipSync(buffer, {filter: file => {
    if (!PARTS.test(file.name)) return false;
    total += file.originalSize;
    if (total > MAX_XML) throw new Error('Слишком большой текстовый слой Word.');
    return true;
  }});
  if (!parts['word/document.xml']) throw new Error('В файле отсутствует основной документ Word.');
  return ['word/document.xml', ...Object.keys(parts).filter(key => key !== 'word/document.xml').sort()]
    .map(name => wordText(strFromU8(parts[name]))).filter(Boolean).join('\n\n');
}

async function readPDF(buffer) {
  const {PDFiumLibrary} = await import('@hyzyla/pdfium');
  const library = await PDFiumLibrary.init();
  try {
    const pdf = await library.loadDocument(buffer);
    try {
      const pieces = [];
      let visible = false;
      for (const page of pdf.pages()) {
        if (pieces.length === 40) throw new Error('Лимит PDF — 40 страниц. Разделите документ.');
        const text = page.getText().trim();
        if (text) visible = true;
        pieces.push('Страница ' + (page.number + 1) + '\n' + (text || '[Нет текстового слоя]'));
      }
      if (!visible) throw new Error('В PDF нет текстового слоя. Сначала распознайте скан.');
      return pieces.join('\n\n');
    } finally {
      pdf.destroy();
    }
  } finally {
    library.destroy();
  }
}

export async function readDocument(path) {
  const format = extname(path).toLowerCase();
  if (!['.txt', '.docx', '.pdf'].includes(format)) throw new Error('Откройте TXT, DOCX или PDF с текстовым слоем.');
  const handle = await open(path, 'r');
  let buffer;
  try {
    const info = await handle.stat();
    if (!info.isFile() || !info.size || info.size > MAX_FILE) throw new Error('Откройте файл размером до 30 МиБ.');
    // One bounded read even if the file grows after stat().
    buffer = Buffer.alloc(info.size + 1);
    let length = 0;
    while (length < buffer.length) {
      const {bytesRead} = await handle.read(buffer, length, buffer.length - length, length);
      if (!bytesRead) break;
      length += bytesRead;
    }
    if (length !== info.size) throw new Error('Файл изменился во время чтения. Откройте его снова.');
    buffer = buffer.subarray(0, length);
  } finally {
    await handle.close();
  }
  let text;
  if (format === '.txt') text = new TextDecoder('utf-8', {fatal: true}).decode(buffer).trim();
  if (format === '.docx') text = readWord(buffer);
  if (format === '.pdf') text = await readPDF(buffer);
  if (!text?.trim()) throw new Error('Документ не содержит текста.');
  if (text.length > 100_000) throw new Error('В документе более 100 000 знаков. Разделите его на части.');
  return {name: basename(path), text};
}

export const exportWord = text => createWord(text, zipSync);
