import {parseDiagram} from './diagram-format.js';

export const ARTIFACT_NAMES = Object.freeze({
  markdown:'Документ', table:'Таблица', chart:'Диаграмма', diagram:'Схема', html:'HTML', code:'Код', presentation:'Презентация',
});
export const ARTIFACT_MAX = 100000;

const kinds = new Map([
  ['md','markdown'],['markdown','markdown'],['table','table'],['csv','table'],['tsv','table'],
  ['html','html'],['chart','chart'],['diagram','diagram'],['presentation','presentation'],['slides','presentation'],
]);

function fence(line) {
  return /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
}

function closes(line, mark) {
  const end = fence(line);
  return end && end[1][0] === mark[0] && end[1].length >= mark.length && !end[2].trim();
}

export function stripOuterFence(text) {
  const lines = text.trim().split(/\r?\n/);
  const start = fence(lines[0]);
  if (!start || lines.length<2 || !closes(lines[lines.length-1],start[1])) return text;
  const body = lines.slice(1,-1);
  return body.some(line=>closes(line,start[1])) ? text : body.join('\n');
}

function markdownCells(line) {
  const cells = [''];
  const text=line.trim();
  for (let i=0; i<text.length; i++) {
    if (text[i]==='|') cells.push('');
    else {
      if (text[i]==='\\' && ['|','\\'].includes(text[i+1])) i++;
      cells[cells.length-1]+=text[i];
    }
  }
  if (!cells[0]) cells.shift();
  if (!cells[cells.length-1]) cells.pop();
  return cells.map(value=>value.trim());
}

function tableStart(lines, index) {
  const rule = lines[index+1];
  if (!rule?.includes('|') || !lines[index].includes('|') || !/^[-:| \t]+$/.test(rule)) return false;
  const cells = markdownCells(rule);
  return cells.length && cells.every(cell=>/^:?-+:?$/.test(cell)) && markdownCells(lines[index]).length === cells.length;
}

export function detectArtifacts(text) {
  if (!text || typeof text !== 'string' || text.length > ARTIFACT_MAX * 4) return [];
  const lines = text.split(/\r?\n/);
  const items = [];
  for (let i=0; i<lines.length && items.length<12; i++) {
    const start = fence(lines[i]);
    let content,kind,title;
    if (start) {
      const first = ++i;
      while (i<lines.length && !closes(lines[i],start[1])) i++;
      if (i===lines.length) break; // An unfinished streaming response is not a result yet.
      const lang = start[2].trim().split(/\s+/,1)[0].toLowerCase();
      kind = kinds.get(lang) || 'code';
      content = lines.slice(first,i).join('\n');
      if (kind==='code' && lang!=='code') title = 'Код · '+lang;
      if(kind==='diagram'||lang==='json'||!lang){
        try {
          title=parseDiagram(content).title;
          kind='diagram';
        } catch { /* Invalid diagrams can still be corrected in the source editor. */ }
      }
      if(!lang&&kind!=='diagram')continue;
      if ((lang==='json' && kind!=='diagram') || kind==='chart') {
        try {
          const chart = parseChart(content);
          kind = 'chart';
          title = chart.title;
        } catch { /* Keep malformed chart data editable, and ordinary JSON as code. */ }
      }
      if (kind==='presentation' || kind==='markdown') title = /^#{1,6}\s+(.+)$/m.exec(content)?.[1];
    } else if (tableStart(lines,i)) {
      const first = i++;
      while (lines[i+1]?.includes('|') && !fence(lines[i+1])) i++;
      content = lines.slice(first,i+1).join('\n');
      kind = 'table';
    }
    if (!content?.trim() || content.length>ARTIFACT_MAX) continue;
    if (kind==='table' && tableStart(content.split('\n',2),0)) {
      const first=content.trimStart().split('\n',1)[0].slice(0,200);
      title=markdownCells(first).filter(Boolean).slice(0,3).join(' · ');
    }
    items.push({kind,content,title:(title?.trim() || ARTIFACT_NAMES[kind]).slice(0,90)});
  }
  return items;
}

export function slidePages(source) {
  const pages = [];
  let page = [], mark;
  function flush() {
    const text = page.join('\n').trim();
    if (text) pages.push(text);
    page = [];
  }
  for (const line of source.split(/\r?\n/)) {
    if (mark) {
      if (closes(line,mark)) mark = null;
    } else if (line.trim()==='---') {
      flush();
      continue;
    } else mark = fence(line)?.[1];
    page.push(line);
  }
  flush();
  if (!pages.length) throw Error('Разделяйте слайды строкой из трёх дефисов.');
  return pages;
}

function delimited(text) {
  // Guess the separator from the header only, ignoring punctuation inside quoted cells.
  const header = text.split('\n',1)[0].replace(/"[^"]*"/g,'');
  const sep = header.includes('\t') ? '\t' : header.includes(';') ? ';' : ',';
  const lines = [];
  let row=[], cell='', quoted=false;
  for (let i=0; i<text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch!=='"') cell+=ch;
      else if (text[i+1]==='"') {cell+='"'; i++;}
      else quoted=false;
    } else if (ch==='"' && !cell) quoted=true;
    else if (ch===sep || ch==='\n') {
      row.push(cell);
      cell='';
      if (ch==='\n') {
        if (row.length>1 || row[0]) lines.push(row);
        row=[];
      }
    } else cell+=ch;
  }
  if (quoted) throw Error('В таблице осталась незакрытая кавычка.');
  lines.push([...row,cell]);
  return lines;
}

export function parseTable(source) {
  const text = source.replace(/\r\n?/g,'\n').replace(/^\ufeff/,'').replace(/^\n+/,'').replace(/([^\n])\n+$/,'$1');
  const lines = text.split('\n');
  const [header,...rows] = tableStart(lines,0)
    ? lines.filter((_,i)=>i!==1).map(markdownCells) : delimited(text);
  if (!header.length || !rows.length) throw Error('Добавьте заголовки столбцов и хотя бы одну строку данных.');
  if (header.length>50 || rows.length>2000 || header.length*rows.length>20000)
    throw Error('Для просмотра доступно до 2 000 строк, 50 столбцов и 20 000 ячеек.');
  if (rows.some(row=>row.length!==header.length))
    throw Error('Число ячеек в строке должно совпадать с числом заголовков.');
  return {header,rows};
}

export function numeric(value) {
  const raw = value.trim().replace(/^\*\*(.+)\*\*$/,'$1').replace(/[%₽€$]$/,'').trimEnd();
  if (!/^[+-]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?$/.test(raw)) return null;
  const number = Number(raw.replace(/\s/g,'').replace(',','.'));
  return Math.abs(number)<=1e100 ? number : null;
}

const collate = new Intl.Collator('ru',{numeric:true,sensitivity:'base'});
export function tableRows(rows, filter, sort) {
  const search = filter.toLowerCase().trim();
  const shown = search ? rows.filter(row=>row.some(value=>value.toLowerCase().includes(search))) : rows;
  if (!sort) return shown;
  const {column,dir} = sort;
  const numericColumn = shown.every(row=>numeric(row[column])!==null);
  return [...shown].sort((a,b)=>dir*(numericColumn ?
    numeric(a[column])-numeric(b[column]) : collate.compare(a[column],b[column])));
}

export function safeCSV(rows) {
  // Quote every cell, guard against formula prefixes (including invisible whitespace)
  // and double embedded quotes so a quoted delimiter cannot create a new formula cell.
  return '\ufeff'+rows.map(row=>row.map(input=>{
    const value = input.replaceAll('\0','');
    const protect = /^[\s\p{Cf}\p{Cc}]*[=+@\-＝＋＠－]/u.test(value) && !/^[+-]\d+(?:[.,]\d+)?$/.test(value);
    return '"'+(protect?"'":'')+value.replaceAll('"','""')+'"';
  }).join(';')).join('\r\n');
}

// Fenced chart format: {"type":"bar","title":"Продажи","labels":["Янв","Фев"],"values":[10,20]}
export function parseChart(source) {
  let data;
  try {data=JSON.parse(source);} catch {throw Error('Проверьте синтаксис JSON диаграммы.');}
  const {type='bar',title='',labels,values}=data || {};
  if (!['line','bar','pie'].includes(type) || typeof title!=='string' || !Array.isArray(labels) ||
      !Array.isArray(values) || !labels.length || labels.length!==values.length ||
      labels.some(x=>typeof x!=='string' && !Number.isFinite(x)) ||
      values.some(x=>!Number.isFinite(x) || Math.abs(x)>1e100))
    throw Error('Укажите тип bar, line или pie, массив подписей labels и столько же чисел в values.');
  if (values.length>100) throw Error('Для диаграммы доступно до 100 значений.');
  if (type==='pie' && (values.some(n=>n<0) || !values.some(n=>n>0)))
    throw Error('Для круговой диаграммы нужны неотрицательные значения с суммой больше нуля.');
  return {type,title,labels:labels.map(String),values};
}
