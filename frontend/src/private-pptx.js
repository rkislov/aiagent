import pptxgen from 'pptxgenjs';

// Coordinates in inches (LAYOUT_WIDE), typography in points.
const W = 40 / 3, H = 7.5, inset = 0.72;
const paper = {bg:'F6F8F6', title:'0D2336', text:'243B4C', accent:'00766C', rule:'C4D3D3'};
const ink = {bg:'0B2135', title:'FFFFFF', text:'E2EDF3', accent:'63E4CC', rule:'395568'};
const ocean = {...ink, bg:'063E43', accent:'9BEED5', rule:'407477'};

// Approximate advance widths in em without querying local fonts or a canvas.
// Leave space for font substitution and measure hard breaks and word wraps.
function advance(char) {
  if (char === '\t') return 3;
  if (/[ .,;:!|ilI'’]/.test(char)) return 0.31;
  if (/[frtгзстГ()[\]{}\/\\-]/.test(char)) return 0.5;
  if (/[ЖШЩЮМФЫЦДЉWmw@%№—]/.test(char)) return 1;
  if (/[жшщюмфыдцA-ZА-ЯЁ]/.test(char)) return 0.81;
  if (/[a-zа-яё\d]/.test(char)) return 0.59;
  return 1.1;
}

function measure(text, w, size, bold) {
  const capacity = w * 72 * 0.93 / size / (bold ? 1.07 : 1);
  let rows = 1, used = 0;
  for (const word of text.split(/(\n|[ \t]+)/)) {
    if (word === '\n') {
      rows++;
      used = 0;
      continue;
    }
    let width = 0;
    for (const char of word) width += advance(char);
    if (used && used + width > capacity && !/^[ \t]/.test(word)) {
      rows++;
      used = 0;
    }
    // Account for long indivisible identifiers, even with no spaces at all.
    if (width > capacity) {
      const extra = Math.floor(width / (capacity - 1.1));
      rows += extra;
      width -= extra * (capacity - 1.1);
    }
    used += width;
  }
  return {text, w, size, bold, h:rows * 1.32 * size / 72};
}

function heading(title, w, h, max, min) {
  for (let size = max; size >= min; size--) {
    const box = measure(title, w, size, true);
    if (box.h <= h) return box;
  }
}

// Emphasise concise figures in place. Never extract, reorder or duplicate a KPI.
function figure(line) {
  return line.length <= 60 && /(?:\d[\s\u202f]*(?:%|₽|€|\$|млн|млрд|тыс\.|руб|п\.п\.)|[+−]\d|\d{2,})/i.test(line);
}

function rows(lines, w, h, max, min) {
  for (let size = max; size >= min; size--) {
    const boxes = [];
    let used = 0;
    for (const line of lines) {
      const key = figure(line);
      const fontSize = key && line.length <= 32 && lines.length <= 3 ? size + 5 : size;
      const box = measure(line, w, fontSize, key);
      used += box.h + (boxes.length ? size * 0.46 / 72 : 0);
      if (used > h) break;
      boxes.push(box);
    }
    if (boxes.length === lines.length) return boxes;
  }
}

function label(slide, box, x, y, color) {
  slide.addText(box.text, {
    x, y, w:box.w, h:box.h, fontFace:'Arial', fontSize:box.size, bold:box.bold, color,
    margin:0, paraSpaceBefore:0, paraSpaceAfter:0, lang:'ru-RU', valign:'middle',
    wrap:true, fit:'shrink', isTextBox:true,
  });
}

function rule(slide, x, y, w, color, width = 0.8) {
  slide.addShape('line', {x, y, w, h:0, line:{color, width}});
}

// A single rotating contour motif, made of native editable ellipse outlines.
function orbit(slide, cx, cy, diameter) {
  const colors = ['2E8492', '30ACA9', '54D8C1', 'A8F5D7', '54D8C1', '30ACA9'];
  const w = diameter * 0.31, h = diameter * 0.65;
  for (let i = 0; i < 30; i++) {
    const angle = i * Math.PI / 15;
    slide.addShape('ellipse', {
      x:cx - w / 2 + diameter * 0.32 * Math.cos(angle),
      y:cy - h / 2 + diameter * 0.32 * Math.sin(angle),
      w, h, rotate:i * 12, line:{color:colors[Math.floor(i/5)], width:diameter * 0.29},
    });
  }
}

const height = boxes => boxes.reduce((sum, box) => sum + box.h, 0);

function list(slide, boxes, x, y, h, theme, dividers) {
  if (!boxes.length) return;
  const gap = (h - height(boxes)) / Math.max(1, boxes.length - (dividers ? 0 : 1));
  if (dividers) y += gap / 2;
  for (const [index, box] of boxes.entries()) {
    if (dividers && index && gap >= 0.22) rule(slide, x, y - gap / 2, box.w, theme.rule);
    label(slide, box, x, y, box.bold ? theme.accent : theme.text);
    y += box.h + gap;
  }
}

// Only use a comparison layout if every line supplies a leading value with
// a unit and a caption. Keep the two original substrings together in order.
function metrics(slide, lines, y, h, theme) {
  if (lines.length < 2 || lines.length > 3) return false;
  const gap = 0.48, w = (W - 2 * inset + gap) / lines.length - gap;
  const leading = /^([+−–-]?\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?\s?(?:(?:млрд|млн|тыс\.)(?:\s?[₽€$])?|[%₽€$]|руб\.?))(\s+\S.*)$/i;
  const pairs = lines.map(line => leading.exec(line));
  if (pairs.some(pair => !pair)) return false;
  for (let size = 52; size >= 36; size -= 2) {
    const values = pairs.map(pair => measure(pair[1], w, size, true));
    if (values.some(box => box.h > size * 1.4 / 72)) continue;
    const captions = pairs.map(pair => measure(pair[2], w, 21, false));
    const block = values[0].h + 0.18 + Math.max(...captions.map(box => box.h));
    if (block > h) return false;
    const top = y + (h - block) / 2;
    for (const [i, value] of values.entries()) {
      const x = inset + i * (w + gap);
      label(slide, value, x, top, theme.accent);
      label(slide, captions[i], x, top + value.h + 0.18, theme.text);
    }
    return true;
  }
  return false;
}

function cover(slide, title, lines, theme) {
  const w = 7.45;
  const head = heading(title, w, lines.length ? 3.1 : 5.7, 49, 31);
  if (!head) return false;
  const boxes = rows(lines, w, 5.62 - head.h, 22, 17);
  if (!boxes) return false;
  const body = height(boxes) + Math.max(0, boxes.length - 1) * 0.18;
  const y = (H - head.h - body - (boxes.length ? 0.36 : 0)) / 2;
  slide.background = {color:theme.bg};
  rule(slide, inset, y - 0.27, 0.82, theme.accent, 3.5);
  label(slide, head, inset, y, theme.title);
  list(slide, boxes, inset, y + head.h + 0.36, body, theme, false);
  orbit(slide, 10.63, H / 2, 4.42);
  return true;
}

function split(slide, title, lines) {
  const edge = 5.1, x = edge + 0.63;
  const head = heading(title, edge - 1.22, 3.12, 38, 25);
  const boxes = head && rows(lines, W - x - inset, H - 1.65, 24, 17);
  if (!boxes) return false;
  slide.background = {color:paper.bg};
  slide.addShape('rect', {x:0, y:0, w:edge, h:H, line:{type:'none'}, fill:{color:ocean.bg}});
  label(slide, head, 0.61, 0.71, ocean.title);
  orbit(slide, edge / 2, 5.55, 2.85);
  list(slide, boxes, x, 0.825, H - 1.65, paper, true);
  return true;
}

function fullPage(slide, title, lines, theme, number) {
  const w = W - 2 * inset;
  for (const max of [38, 28, 21]) {
    const head = heading(title, w, lines.length ? 2.5 : 6, max, 17);
    if (!head) break;
    const top = 1.17 + head.h, h = H - top - 0.62;
    const boxes = rows(lines, w, h, Math.min(max - 4, lines.length <= 2 ? 30 : 24), 13);
    if (!boxes) continue;
    slide.background = {color:theme.bg};
    label(slide, head, inset, lines.length ? 0.52 : (H - head.h) / 2, theme.title);
    if (lines.length) {
      rule(slide, inset, top - 0.33, w, theme.rule);
      rule(slide, inset, top - 0.33, 1.08, theme.accent, 3);
      if (!metrics(slide, lines, top, h, theme)) list(slide, boxes, inset, top, h, theme, true);
    }
    return;
  }
  throw new RangeError('На слайде ' + number + ' слишком много текста. Попросите модель сократить его.');
}

function clean(value) {
  if (typeof value !== 'string') throw new TypeError('Неверный формат текста слайда.');
  // Keep the content as plain text. PptxGenJS escapes XML metacharacters.
  return value.replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff\ufffe\uffff]/gu, ' ');
}

export async function exportDeck(slides) {
  if (!Array.isArray(slides) || !slides.length) throw new TypeError('Нет слайдов для экспорта.');
  const deck = new pptxgen();
  deck.layout = 'LAYOUT_WIDE';
  deck.author = deck.company = 'ai.agent';
  deck.title = deck.subject = '';
  deck.theme = {headFontFace:'Arial', bodyFontFace:'Arial', lang:'ru-RU'};
  for (const [index, item] of slides.entries()) {
    if (!Array.isArray(item?.lines)) throw new TypeError('Неверный формат слайда.');
    const lines = item.lines.map(clean).filter(line => line.trim());
    const headingText = clean(item.title);
    const title = headingText.trim() ? headingText : lines.shift();
    if (!title) throw new TypeError('Пустой слайд ' + (index + 1) + '.');
    const slide = deck.addSlide();
    const closing = index > 0 && index === slides.length - 1;
    const hero = !index || closing || lines.length <= 1;
    const theme = closing ? ocean : !index || index % 4 === 3 ? ink : paper;
    if (hero && cover(slide, title, lines, theme)) continue;
    if (!hero && index % 4 === 2 && split(slide, title, lines)) continue;
    fullPage(slide, title, lines, theme, index + 1);
  }
  return deck.write({outputType:'uint8array'});
}
