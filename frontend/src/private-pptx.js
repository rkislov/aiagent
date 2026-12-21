import pptxgen from 'pptxgenjs';
import {strFromU8, strToU8, unzipSync, zipSync} from 'fflate';
import profiles from '../../superagent/web/static/presentation-profiles.json' with {type:'json'};

// Coordinates in inches (LAYOUT_WIDE), typography in points.
const W = 40 / 3, H = 7.5, inset = 0.72, width = W - 2 * inset;

function mix(a, b, t) {
  return [0,2,4].map(i => {
    const channel = color => parseInt(color.slice(i, i + 2), 16);
    return Math.round(channel(a) * (1 - t) + channel(b) * t).toString(16).padStart(2, '0');
  }).join('').toUpperCase();
}

function luminance(hex) {
  return [0.2126, 0.7152, 0.0722].reduce((sum, weight, i) => {
    const value = parseInt(hex.slice(i * 2, i * 2 + 2), 16) / 255;
    return sum + weight * (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  }, 0);
}

// Keep raw brand colours for artwork, and adjust only the ink used on text.
function palette(id) {
  const profile = profiles.find(row => row.id === id) || profiles.find(row => row.id === 'executive');
  const a = profile.accent.slice(1).toUpperCase(), b = profile.secondary.slice(1).toUpperCase();
  const dark = profile.theme === 'dark';
  const bg = dark ? mix('090F1D', a, 0.13) : mix('FFFFFF', b, 0.045);
  const title = dark ? 'FFFFFF' : mix('0A1723', a, 0.12);
  const accent = color => {
    for (let step = 0; step < 10; step++) {
      const ink = mix(color, title, step / 10);
      const ratio = (luminance(ink) + 0.05) / (luminance(bg) + 0.05);
      if (Math.max(ratio, 1 / ratio) >= 4.5) return ink;
    }
    return title;
  };
  return {id:profile.id, a, b, bg, title, accent:accent(a), secondary:accent(b),
    text:mix(title, bg, 0.14), rule:mix(bg, title, 0.22),
    face:profile.id === 'story' ? 'Georgia' : 'Arial'};
}

// Approximate advance widths in em without querying local fonts or a canvas.
// Leave space for font substitution and measure hard breaks and word wraps.
function advance(char) {
  if (char === '\t') return 3;
  if (/[ \u00a0.,;:!|ilI'’]/.test(char)) return 0.31;
  if (/[frtгзстГ()[\]{}\/\\-]/.test(char)) return 0.5;
  if (/[ЖШЩЮМФЫЦДЉWmw@%№—]/.test(char)) return 1;
  if (/[жшщюмфыдцA-ZА-ЯЁ]/.test(char)) return 0.81;
  if (/[a-zа-яё\d]/.test(char)) return 0.59;
  return 1.1;
}

function measure(text, w, size, bold) {
  // Keep short Russian prepositions with the next word, and numbers with units.
  text = text.replace(/(^|\s)(в|со?|из|от|к|до|по|во|у|на|для|за|о|об) (?=\p{L})/giu, '$1$2\u00a0')
    .replace(/(\d) (?=(?:[%€$₽]|тыс\.|млн|млрд|руб\.?|дней|дня|день|час(?:ов|а)?|минут[ыау]?|секунд[ыау]?|км|кг)(?!\p{L}))/giu, '$1\u00a0');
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

function label(slide, box, x, y, color, fontFace = 'Arial') {
  slide.addText(box.text, {
    x, y, w:box.w, h:box.h, fontFace, fontSize:box.size, bold:box.bold, color,
    margin:0, paraSpaceBefore:0, paraSpaceAfter:0, lang:'ru-RU', valign:'middle',
    wrap:true, fit:'shrink', isTextBox:true,
  });
}

function rule(slide, x, y, w, color, width = 0.8, h = 0) {
  slide.addShape('line', {x, y, w, h, line:{color, width}});
}

function shape(slide, type, x, y, w, h, color) {
  slide.addShape(type, {x, y, w, h, line:{type:'none'}, fill:{color}});
}

// Independent, editable motifs. No logos, remote illustrations or rasterised text.
function artwork(slide, {id, a, b, bg}) {
  const x = 8.67, y = 1.75, d = 4;
  const circle = (cx, cy, r, color) => shape(slide, 'ellipse', cx-r, cy-r, 2*r, 2*r, color);
  if (id === 'creative') {
    // A twisting aperture, built from editable outlines.
    for (let i = 0; i < 17; i++) {
      const t = i / 16, side = 3.64 - 2.92 * t;
      slide.addShape('rect', {
        x:x+(d-side)/2, y:y+(d-side)/2, w:side, h:side,
        rotate:5*i, line:{color:mix(a,b,t), width:2.6},
      });
    }
  } else if (id === 'pitch') {
    for (let i = 0; i < 28; i++) {
      const angle = i * Math.PI / 14;
      slide.addShape('ellipse', {
        x:x+1.12+0.91*Math.cos(angle), y:y+0.28+0.91*Math.sin(angle),
        w:1.76, h:3.44, rotate:i*360/28, line:{color:mix(a, b, (1+Math.sin(angle))/2), width:2.5},
      });
    }
  } else if (id === 'story') {
    circle(x+2, y+1.7, 1.85, mix(b,bg,0.8));
    circle(x+2, y+1.7, 1.48, b);
    shape(slide, 'rect', x, y+2.18, d, 1.4, bg);
    for (let i = 0; i < 14; i++) {
      const span = 3.92 - i*0.2;
      shape(slide, 'rect', x+(d-span)/2, y+2.21+i*0.145, span, 0.11-i*0.006, mix(a, b, i/14));
    }
  } else if (id === 'training') {
    circle(x+0.97, y+0.97, 0.97, a);
    circle(x+0.97, y+0.97, 0.46, bg);
    shape(slide, 'rtTriangle', x+2.06, y, 1.94, 1.94, b);
    shape(slide, 'rect', x, y+2.06, 1.94, 1.94, mix(a, b, 0.34));
    circle(x+3.03, y+3.03, 0.97, b);
    shape(slide, 'rect', x+2.06, y+2.06, 0.97, 0.97, b);
  } else if (id === 'data') {
    for (let i = 0; i < 9; i++) for (let j = 0; j < 9; j++) {
      const t = (1 + Math.cos(Math.hypot(i-2, j-5) * 0.78)) / 2;
      circle(x+i*0.5, y+j*0.5, 0.05 + t*0.18, mix(a,b,t));
    }
  } else {
    for (let i = 0; i < 21; i++) {
      const top = 0.84 * Math.sin(i * 0.225 + 0.65);
      const bottom = 0.76 * Math.sin(i * 0.225 - 0.63);
      shape(slide,'rect',x+i*0.195, y+0.48+top, 0.157, 3.04+bottom-top, mix(a,b,i/20));
    }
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

function cover(slide, title, lines, theme) {
  const w = 7.36;
  const head = heading(title, w, lines.length ? 3.1 : 5.7, 51, 30);
  if (!head) return false;
  const boxes = rows(lines, w, 5.55 - head.h, 23, 18);
  if (!boxes) return false;
  const body = height(boxes) + Math.max(0, boxes.length - 1) * 0.18;
  const y = (H - head.h - body - (boxes.length ? 0.36 : 0)) / 2;
  rule(slide, inset, y - 0.27, 0.76, theme.a, 4);
  rule(slide, inset + 0.86, y - 0.27, 0.32, theme.b, 4);
  label(slide, head, inset, y, theme.title, theme.face);
  list(slide, boxes, inset, y + head.h + 0.36, body, theme, false);
  artwork(slide, theme);
  return true;
}

function statement(slide, title, lines, theme) {
  const available = lines.length ? 3.4 : 5.7;
  const head = heading(title, width, available, 56, 32);
  if (!head) return false;
  // Narrow a multiline headline until the next reduction would add a line.
  // This keeps short closing words together without hard breaks in the text.
  if (head.h > head.size * 1.4 / 72) {
    for (let w = width - 0.3; w > width * 0.62; w -= 0.3) {
      if (measure(title,w,head.size,true).h > head.h) break;
      head.w = w;
    }
  }
  const boxes = rows(lines, width - 0.5, 5.4 - head.h, 29, 19);
  if (!boxes) return false;
  const h = height(boxes) + Math.max(0, lines.length - 1) * 0.24;
  const y = (H - head.h - h - 0.48) / 2;
  label(slide, head, inset, y, theme.title, theme.face);
  if (boxes.length) {
    const top = y + head.h + 0.48;
    rule(slide, inset, top, 0, theme.a, 4, h);
    list(slide, boxes, inset + 0.5, top, h, theme, false);
  }
  return true;
}

// Keep the metric and its context in their original order, including qualifiers.
// Only detach an unambiguous leading or trailing quantity with its unit.
function keyFigure(line) {
  if (!line || line.length > 200) return null;
  const quantity = /[+−-]?\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?[ \u00a0\u202f]?(?:(?:тыс\.|млн|млрд)\s*)?(?:[%₽€$]|руб\.?|рублей|рубля|рубль|дней|дня|день|час(?:ов|а)?|минут[ыау]?|мин\.|секунд[ыау]?|сек\.|ч|км|кг|шт\.|п\.\s?п\.)(?=$|\s)/gi;
  const hits = [...line.matchAll(quantity)];
  if (hits.length !== 1) return null;
  const {0:value, index} = hits[0];
  const end = index + value.length;
  const caption = index ? line.slice(0,index) : line.slice(end);
  if (index && (end !== line.length || !/[:—–-]\s+$/.test(caption))) return null;
  return {value, index, caption};
}

function metric(slide, lines, y, h, theme) {
  const key = keyFigure(lines[0]);
  if (!key) return false;
  const {value, index, caption} = key;
  const w = lines.length > 1 ? 5.42 : width;
  const detail = rows(lines.slice(1), width-6.2, h, 23, 18);
  if (!detail) return false;
  for (let size = lines.length > 1 ? 98 : 114; size >= 44; size -= 2) {
    const big = measure(value,w,size,true);
    if (big.h > size * 1.4 / 72) continue;
    const detailText = index ? caption.replace(/[:—–-]\s+$/, '').trim() : caption;
    const small = detailText ? measure(detailText,w,lines.length > 1 ? 21 : 26,false) : null;
    const gap = small ? small.h + 0.12 : 0;
    if (big.h + gap > h) continue;
    const top = y + (h - big.h - gap) / 2;
    if (index && small) label(slide, small, inset, top, theme.text);
    label(slide, big, inset, top + (index ? gap : 0), theme.accent);
    if (!index && small) label(slide, small, inset, top + big.h + 0.12, theme.text);
    if (detail.length) {
      rule(slide, inset + 5.8, y+0.22, 0, theme.rule, 1, h-0.44);
      list(slide, detail, inset + 6.2, y, h, theme, true);
    }
    return true;
  }
  return false;
}

// Split a short caption only at a visible separator. No manufactured labels.
function captioned(line, w, size) {
  const parts = /^(.{1,32}?)(:\s+|\s+[—–-]\s+)(\S.+)$/.exec(line);
  if (!parts) return [measure(line, w, size, true)];
  return [measure(parts[1], w, size, true), measure(parts[3], w, Math.max(17, size - 5), false)];
}

// Align neighbouring captions and their details even when just one wraps.
function rowSize(parts) {
  const head = Math.max(...parts.map(([box]) => box.h));
  const body = Math.max(...parts.map(([,box]) => box?.h || 0));
  return {head, height:head + (body ? body+0.14 : 0)};
}

function compare(slide, lines, y, h, theme) {
  if (![2,4].includes(lines.length)) return false;
  const w = (width - 0.86) / 2, cell = h * 2 / lines.length;
  for (let size = lines.length === 2 ? 33 : 26; size >= 18; size--) {
    const pairs = lines.map(line => captioned(line,w,size));
    const sizes = [rowSize(pairs.slice(0,2))];
    if (pairs.length === 4) sizes.push(rowSize(pairs.slice(2)));
    if (sizes.some(size => size.height + 0.32 > cell)) continue;
    rule(slide, W/2, y, 0, theme.rule, 1, h);
    if (lines.length === 4) rule(slide, inset, y+cell, width, theme.rule);
    pairs.forEach(([head, body], i) => {
      const x = inset + (i%2)*(w+0.86), top = y + Math.floor(i/2)*cell;
      const row = sizes[Math.floor(i/2)], dy = (cell - row.height)/2;
      label(slide, head, x, top+dy+row.head-head.h, i%2 ? theme.secondary : theme.accent);
      if (body) label(slide, body, x, top+dy+row.head+0.14, theme.text);
    });
    return true;
  }
  return false;
}

function timeline(slide, lines, y, h, theme) {
  const count = lines.length;
  if (count < 2 || count > 5) return false;
  const step = (width+0.31)/count;
  for (let size = 28 - count; size >= 18; size--) {
    const stages = lines.map(line => captioned(line,step-0.31,size));
    const row = rowSize(stages);
    if (row.height + 0.8 > h) continue;
    const center = y + (h - row.height - 0.56) / 2;
    rule(slide, inset+0.12, center, width-0.12, theme.rule, 1.6);
    stages.forEach(([head, body], i) => {
      const x = inset + i*step;
      const color = mix(theme.a, theme.b, i/(count-1));
      shape(slide, 'ellipse', x, center-0.13, 0.26, 0.26, color);
      shape(slide, 'ellipse', x+0.075, center-0.055, 0.11, 0.11, theme.bg);
      label(slide, head, x, center+0.34, theme.title);
      if (body) label(slide, body, x, center+0.48+row.head, theme.text);
    });
    return true;
  }
  // Longer steps stay in order on a vertical axis.
  const boxes = rows(lines,width-0.6,h,23,17);
  if (!boxes) return false;
  const gap = (h-height(boxes))/count;
  let top = y+gap/2;
  const start = top+boxes[0].h/2;
  rule(slide,inset+0.1,start,0,theme.rule,1.5,y+h-gap/2-boxes.at(-1).h/2-start);
  for (const [i,box] of boxes.entries()) {
    shape(slide,'ellipse',inset,top+box.h/2-0.1,0.2,0.2,mix(theme.a,theme.b,i/(count-1)));
    label(slide,box,inset+0.6,top,theme.title);
    top += box.h + gap;
  }
  return true;
}

// A chart is opt-in. Accept only one clearly comparable series, without
// rounding, guessed scales, derived totals, approximation signs or conversion.
const seriesRow = /^([\p{L}\d][\p{L}\d .()&'-]*?)(?:\s+[—–-]\s+|:\s+)(\d{1,8}(?:[.,]\d{1,2})?)\s*(%|₽|€|\$|(?:(?:тыс\.|млн|млрд) )?(?:руб\.?|₽|€|\$)|шт\.|км|кг|ч|мин\.)$/u;
function chart(slide, lines, y, h, theme) {
  if (h < 3.6 || lines.length < 2 || lines.length > 5) return false;
  const parsed = lines.map(line => seriesRow.exec(line));
  if (parsed.some(row => !row || row[3] !== parsed[0][3])) return false;
  const names = parsed.map(row => row[1].trim());
  const unit = parsed[0][3];
  const values = parsed.map(row => Number(row[2].replace(',', '.')));
  if (new Set(names.map(s => s.toLowerCase())).size !== lines.length || !Math.max(...values)) return false;
  const w = width/lines.length - 0.35;
  if (names.some(name => measure(name,w,17,false).h > 0.64)
      || parsed.some(row => measure(row[2]+' '+unit,w,19,true).h > 0.37)) return false;
  const decimals = Math.max(...parsed.map(row => row[2].split(/[.,]/)[1]?.length || 0));
  const format = (decimals ? '0.'+'#'.repeat(decimals) : '0') + '" ' + unit + '"';
  // PptxGenJS 4.0.1 writes numeric zero as an empty XLSX cell. Its numeric
  // chart and worksheet writers both preserve the canonical string "0".
  const series = {name:unit, labels:names, values:values.map(value => value === 0 ? '0' : value)};
  slide.addChart('bar', [series], {
    x:inset, y, w:width, h, showTitle:false, showLegend:false, showValue:true,
    barDir:'col', barGrouping:'clustered', barGapWidthPct:lines.length <= 3 ? 100 : 60,
    chartColors:values.map((_,i) => mix(theme.a,theme.b,i/(values.length-1))),
    catAxisLabelFontFace:'Arial', catAxisLabelFontSize:17, catAxisLabelColor:theme.text,
    catAxisLineColor:theme.rule, catAxisMajorTickMark:'none', catAxisMinorTickMark:'none',
    catGridLine:{style:'none'}, valGridLine:{style:'none'},
    valAxisMinVal:0, valAxisMaxVal:Math.max(...values)*1.25, valAxisHidden:true,
    dataLabelFormatCode:format, dataLabelPosition:'outEnd', dataLabelFontFace:'Arial',
    dataLabelFontSize:19, dataLabelColor:theme.title, dataLabelFontBold:true,
  });
  return true;
}

// The first row is the supplied header. Treat every cell as literal text,
// including percentages, dates, leading zeros and formula-like strings.
function table(slide, lines, y, h, theme) {
  if (lines.length < 3 || lines.length > 5 || lines.some(line => /\n|\\\|/.test(line))) return false;
  const cells = lines.map(line => line.split('|').map(cell => cell.trim()));
  const count = cells[0].length;
  if (count < 2 || count > 4 || cells.some(row => row.length !== count ||
      row.some(cell => !cell) || row.every(cell => /^:?-{2,}:?$/.test(cell)))) return false;
  const sum = values => values.reduce((total,value) => total + value, 0);
  const numeric = cells[0].map((_,col) => col > 0 &&
    cells.slice(1).every(row => /^[<>≤≥±+−-]?\s*\d/.test(row[col])));
  const pad = 0.21;
  for (let size = 23; size >= 17; size--) {
    // Reserve room for the longest unbreakable word and keep figures whole.
    // Share remaining space in proportion to each column's wrapping needs.
    const minimum = Array(count).fill(width / count * 0.51);
    const ideal = Array(count).fill(0);
    const data = cells.map((row,i) => row.map((text,j) => {
      const fontSize = i ? size : Math.max(size-2,17), bold = !i || !j;
      const box = measure(text,width,fontSize,bold);
      const span = word => 2*pad + sum(Array.from(word,advance))*fontSize*(bold ? 1.07 : 1)/(72*0.93);
      const unbroken = i && numeric[j] ? [box.text] : box.text.split(/[ \t]+/);
      minimum[j] = Math.max(minimum[j], ...unbroken.map(span));
      ideal[j] = Math.max(ideal[j],span(box.text));
      return {text:box.text, options:{
        fontSize, bold, lang:'ru-RU', align:numeric[j] ? 'right' : 'left',
        color:!i ? theme.bg : !j ? theme.title : theme.text,
        fill:{color:!i ? theme.accent : i%2 ? theme.bg : mix(theme.bg,theme.accent,0.07)},
      }};
    }));
    const extra = width - sum(minimum);
    if (extra < 0) continue;
    const needs = ideal.map((w,j) => Math.max(0, w-minimum[j]));
    const total = sum(needs);
    const colW = minimum.map((w,j) => w + Math.min(extra,total)*(total ? needs[j]/total : 0)
      + Math.max(0,extra-total)/count);
    const rowH = data.map(row => 0.21 + Math.max(...row.map(({text,options},j) =>
      measure(text,colW[j]-2*pad,options.fontSize,options.bold).h)));
    if (sum(rowH) > h) continue;
    const extraPad = Math.min(0.52,(h-sum(rowH))/rowH.length);
    for (let i=0; i<rowH.length; i++) rowH[i] += extraPad*(i ? 1 : 0.6);
    const none = {type:'none'}, edge = {type:'solid',color:theme.rule,pt:0.65};
    slide.addTable(data,{
      x:inset, y:y+(h-sum(rowH))/2, w:width, h:sum(rowH), colW, rowH,
      margin:[0.08,pad,0.08,pad], border:[none,none,edge,none],
      fontFace:'Arial', valign:'middle', autoPage:false,
    });
    return true;
  }
  return false;
}

const layouts = new Map(Object.entries({chart, compare, timeline, metric, table}));
function fullPage(slide, title, lines, theme, number, layout) {
  for (const max of [38, 28, 21]) {
    const head = heading(title, width, lines.length ? 2.5 : 6, max, 17);
    if (!head) break;
    const top = 1.17 + head.h, h = H - top - 0.62;
    const boxes = rows(lines, width, h, Math.min(max - 4, lines.length <= 2 ? 30 : 24), 13);
    if (!boxes) continue;
    label(slide, head, inset, lines.length ? 0.52 : (H - head.h) / 2, theme.title, theme.face);
    if (!lines.length) return;
    rule(slide, inset, top - 0.33, width, theme.rule);
    rule(slide, inset, top - 0.33, 1.08, theme.a, 3);
    if (layouts.get(layout)?.(slide,lines,top,h,theme)) return;
    list(slide, boxes, inset, top, h, theme, true);
    return;
  }
  throw new RangeError('На слайде ' + number + ' слишком много текста. Попросите модель сократить его.');
}

function clean(value) {
  if (typeof value !== 'string') throw new TypeError('Неверный формат текста слайда.');
  // Keep the content as plain text. PptxGenJS escapes XML metacharacters.
  return value.replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff\ufffe\uffff]/gu, ' ');
}

// Run in the local worker. Keep the uncompressed bytes of every unrelated
// part exactly as they were, including masters, media, notes and animations.
export async function patchDeck({source,updates,word=false}) {
  const paths=new Set();
  let total=0;
  const parts=unzipSync(new Uint8Array(await source.arrayBuffer()), {filter:part=>{
    const key=part.name.toLowerCase();
    if (paths.has(key) || paths.size>=16384 || !Number.isSafeInteger(part.originalSize)
        || part.originalSize<0 || (!part.compression && part.size!==part.originalSize)
        || /(^\/|\\|(?:^|\/)(?:\.{1,2}|__proto__|constructor|prototype)(?:\/|$)|^_xmlsignatures\/|vbaproject\.bin$)/.test(key))
      throw Error();
    paths.add(key);
    total+=part.originalSize;
    if (total>300*1024*1024) throw Error();
    return true;
  }});
  for (const [path,content] of Object.entries(updates)) {
    if(word){
      if(!['word/document.xml','word/settings.xml','word/_rels/document.xml.rels','[Content_Types].xml'].includes(path)||
          (!parts[path] && paths.has(path.toLowerCase())))throw Error();
    } else if (!/^(?:\[Content_Types\]\.xml|ppt\/(?:slides|notesSlides)\/(?:_rels\/)?[^/]+\.xml(?:\.rels)?)$/.test(path)
        || (!parts[path] && paths.has(path.toLowerCase()))) throw Error();
    parts[path]=content;
  }
  return zipSync(parts, {level:1});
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
    const theme = palette(item.style ?? slides[0].style);
    slide.background = {color:theme.bg};
    let layout = item.layout || 'auto';
    if (layout === 'auto') {
      if (!index && slides.length > 1) layout = 'cover';
      else if (keyFigure(lines[0])) layout = 'metric';
      else if (lines.length <= 1) layout = 'statement';
      else if (theme.id === 'training') layout = 'timeline';
      else if ([2,4].includes(lines.length)) layout = 'compare';
    }
    // Keep source phrasing and units available in the presenter view even
    // when the model did not include a separate spoken explanation.
    slide.addNotes(item.notes ? clean(item.notes) : lines.join('\n') || title);
    if (layout === 'cover' && cover(slide,title,lines,theme)) continue;
    if (layout === 'statement' && statement(slide,title,lines,theme)) continue;
    fullPage(slide, title, lines, theme, index + 1, layout);
  }
  const bytes = await deck.write({outputType:'uint8array'});
  if (slides.length === 1) return bytes;
  // PptxGenJS 4.0.1 declares a master per slide but writes only the shared one.
  // Match only the library's generated declarations, never user-supplied XML.
  const parts = unzipSync(bytes);
  const key = '[Content_Types].xml';
  const types = strFromU8(parts[key]);
  const cleanTypes = types.replace(/<Override PartName="\/(ppt\/slideMasters\/slideMaster\d+\.xml)" [^>]+\/>/g,
    (tag, path) => parts[path] ? tag : '');
  if (types === cleanTypes) return bytes;
  parts[key] = strToU8(cleanTypes);
  return zipSync(parts, {level:1});
}
