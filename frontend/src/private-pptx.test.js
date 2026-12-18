import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser} from '@xmldom/xmldom';
import {strFromU8, unzipSync} from 'fflate';
import {exportDeck} from './private-pptx.js';
import profiles from '../../superagent/web/static/presentation-profiles.json' with {type:'json'};

const elements = (node, tag) => Array.from(node.getElementsByTagName(tag));
const xml = file => new DOMParser().parseFromString(strFromU8(file), 'application/xml');

test('local PPTX keeps every slide and editable text in order with no external resources', async () => {
  const slides = [
    {title:'Итоги работы', lines:['ООО «Маяк» & партнёры']},
    {title:'Изменения', lines:['+23% новых заказов','−12,5% расходов','8 млн рублей']},
    {title:'Поддержка', lines:['Вопросы клиентов','Срок ответа сократился до 12 ч']},
    {title:'Переданные данные', lines:['<img src="https://example.invalid/x.png">','a@b.test']},
    {title:'Длинные строки', lines:Array.from({length:5}, (_,i) => i + ' — ' + 'Данные клиента '.repeat(12))},
    {title:'Завершение', lines:['Результат сверим через неделю']},
  ];
  const bytes = await exportDeck(slides);
  assert.ok(bytes instanceof Uint8Array);
  const files = unzipSync(bytes);
  assert.equal(elements(xml(files['ppt/presentation.xml']), 'p:sldId').length, slides.length);
  const overrides = elements(xml(files['[Content_Types].xml']), 'Override');
  for (const tag of overrides) {
    const path = tag.getAttribute('PartName').slice(1);
    assert.ok(files[path], 'Missing PPTX part ' + path);
  }
  assert.ok(overrides.some(node=>node.getAttribute('PartName')==='/ppt/slideMasters/slideMaster1.xml'));
  for (const [name, file] of Object.entries(files)) {
    if (name.endsWith('.rels')) assert.doesNotMatch(strFromU8(file), /TargetMode="External"/);
    assert.doesNotMatch(name, /^ppt\/media\/.+/);
  }
  assertTextLayout(files,slides);
});

function assertTextLayout(files,slides) {
  for (const [i, slide] of slides.entries()) {
    const doc = xml(files['ppt/slides/slide' + (i + 1) + '.xml']);
    const text = elements(doc, 'a:t').map(node => node.textContent).join('').replaceAll('\u00a0',' ');
    const original = [slide.title, ...slide.lines].join('');
    if (text !== original && ['compare','timeline','metric','auto'].includes(slide.layout)) {
      // A caption and its body are now separate text boxes. Source stays in notes.
      const notes = xml(files['ppt/notesSlides/notesSlide'+(i+1)+'.xml']);
      const saved = elements(notes,'a:t').map(node=>node.textContent).join('');
      for (const line of slide.lines) assert.ok(saved.includes(line));
      const compact = s => s.replace(/:\s+|\s+[–—-]\s+|\s/g,'');
      assert.equal(compact(text),compact(original));
    } else assert.equal(text,original);
    const boxes = [];
    for (const shape of elements(doc, 'p:sp').filter(sp => elements(sp, 'a:t').length)) {
      const [off] = elements(shape, 'a:off'), [ext] = elements(shape, 'a:ext');
      const x = +off.getAttribute('x'), y = +off.getAttribute('y');
      const right = x + +ext.getAttribute('cx'), bottom = y + +ext.getAttribute('cy');
      assert.ok(x >= 0 && y >= 0 && right <= 12192000 && bottom <= 6858000);
      assert.ok(boxes.every(b => b.right <= x || b.bottom <= y || b.x >= right || b.y >= bottom));
      boxes.push({x,y,right,bottom});
    }
  }
}

test('all profile covers use distinct editable artwork, both profile colours and source text', async () => {
  const slides = profiles.map(({id}) => ({
    style:id, layout:'cover', title:'Первый шаг', lines:['Общий план работы'],
  }));
  const files = unzipSync(await exportDeck(slides));
  assertTextLayout(files, slides);
  const artwork = new Set();
  for (const [i, profile] of profiles.entries()) {
    const doc = xml(files['ppt/slides/slide'+(i+1)+'.xml']);
    const colors = elements(doc,'a:srgbClr').map(node => node.getAttribute('val'));
    for (const hex of [profile.accent, profile.secondary]) assert.ok(colors.includes(hex.slice(1).toUpperCase()));
    artwork.add(elements(doc,'a:prstGeom').map(node => node.getAttribute('prst')).join(' '));
    assert.equal(elements(doc,'p:pic').length, 0);
  }
  assert.equal(artwork.size, profiles.length);
});

test('metric, comparison, statement and timeline keep original text, order, units and readable bounds', async () => {
  const slides = [
    {style:'pitch', layout:'metric', title:'Рост аудитории', lines:['42 % участников вернулись', 'Данные за март']},
    {layout:'metric', title:'Получение заказа', lines:['4 минуты занимает выдача','Раньше уходило 12 минут']},
    {layout:'metric', title:'Выручка', lines:['Продажи — 12,7 млн ₽']},
    {layout:'compare', title:'Предложения', lines:['Вариант А: 18 дней','Второй вариант — 30 дней']},
    {layout:'compare', title:'Различия', lines:['А: 300 ₽','Б: до 15 часов','В: 18 часов','Г: нет данных']},
    {style:'story', layout:'statement', title:'Что изменилось', lines:['Результат сверим через неделю']},
    ...[2,3,4,5].map(count => ({style:'training', layout:'timeline', title:'Этапы',
      lines:Array.from({length:count}, (_,i) => 'Этап ' + (i+1) + ': проверка документа')})),
    {layout:'timeline', title:'Поэтапная сверка', lines:Array(5).fill('Проверьте соответствие перечня документов и накладных по итогам отчётного периода.')},
    {layout:'auto', title:'Динамика', lines:['10 % заявок поступают в первой половине дня']},
    {layout:'auto', title:'Заявки', lines:['10 % заявок поступают во второй половине дня']},
  ];
  const files = unzipSync(await exportDeck(slides));
  assertTextLayout(files,slides);
  for (const [i,slide] of slides.entries()) {
    const doc = xml(files['ppt/slides/slide'+(i+1)+'.xml']);
    const sizes = elements(doc,'a:rPr').map(node => Number(node.getAttribute('sz')));
    assert.ok(Math.min(...sizes) >= 1700);
    if (slide.layout === 'metric' || slide.layout === 'auto') assert.ok(Math.max(...sizes) >= 4400);
    if (slide.layout === 'timeline') {
      const dots = elements(doc,'a:prstGeom').filter(node => node.getAttribute('prst') === 'ellipse');
      assert.ok(dots.length >= slide.lines.length);
    }
  }
});

test('charts embed an editable local workbook in source order without percent rescaling', async () => {
  const slides = [
    {style:'data', layout:'chart', title:'Отделы', lines:['Первый — 42 %','Второй — 18 %','Третий — 0 %']},
    {layout:'chart', title:'Выручка', lines:['Май — 1,25 млн ₽','Июнь — 2,35 млн ₽']},
  ];
  const files = unzipSync(await exportDeck(slides));
  for (const [i, [unit, labels, values]] of [
    ['%', ['Первый','Второй','Третий'], ['42','18','0']],
    ['млн ₽', ['Май','Июнь'], ['1.25','2.35']],
  ].entries()) {
    const n = i+1, doc = xml(files['ppt/slides/slide'+n+'.xml']);
    assert.equal(elements(doc,'c:chart').length,1);
    const chart = xml(files['ppt/charts/chart'+n+'.xml']);
    const read = tag => elements(elements(chart,tag)[0],'c:v').map(node => node.textContent);
    assert.deepEqual(read('c:cat'), labels);
    assert.deepEqual(read('c:val'), values);
    assert.ok(elements(chart,'c:numFmt')[0].getAttribute('formatCode').includes('" '+unit+'"'));
    assert.equal(elements(chart,'c:externalData').length, 1);
    const notes = xml(files['ppt/notesSlides/notesSlide'+n+'.xml']);
    assert.equal(elements(notes,'a:t')[0].textContent,slides[i].lines.join('\n'));
    const workbook = unzipSync(files['ppt/embeddings/Microsoft_Excel_Worksheet'+n+'.xlsx']);
    const data = elements(xml(workbook['xl/worksheets/sheet1.xml']),'c')
      .filter(node => !node.hasAttribute('t')).map(node => node.textContent);
    assert.deepEqual(data,values);
    for (const [path,file] of [...Object.entries(files),...Object.entries(workbook)]) {
      if (path.endsWith('.rels')) assert.doesNotMatch(strFromU8(file), /TargetMode="External"/);
    }
  }
});

test('ambiguous data, mixed units, duplicate categories and non-chart requests stay as text', async () => {
  const slides = [
    ['Один — 42 %'], ['А — 25 %','Б — 5 ₽'], ['А — 12 %','а — 8 %'],
    ['А — около 50 %','Б — 12 %'], ['А — 42','Б — 7'], ['А — 0 ₽','Б — 0 ₽'],
    ['А — 1,234 ₽','Б — 2,000 ₽'], ['А — 5 %','Б — 8 %','Прогноз до 2028 года'],
    ['Рост — 5–7 %','Снижение — 9 %'], ['До — 43 %','После — 52 % (план)'],
  ].map(lines => ({layout:'chart',title:'Сравнение',lines}));
  slides.push({title:'Данные в тексте',layout:'statement',lines:['А — 20 %','Б — 55 %']});
  const files = unzipSync(await exportDeck(slides));
  assertTextLayout(files,slides);
  assert.ok(!Object.keys(files).some(path => path.endsWith('.xlsx') || path.startsWith('ppt/charts/chart')));
});

test('editable tables keep the header, literal cell values, units and source order in one slide', async () => {
  const slides = [
    {style:'training', layout:'table', title:'Шаги', lines:[
      'Шаг | Действия','Получение заявки | Сверьте номер заказа и дату поступления заявки.',
      'Согласование | Уточните адрес и порядок доставки.']},
    {style:'pitch', layout:'table', title:'Стоимость', lines:[
      'Артикул | Цена | Изменение','000104 | 15 780,12 ₽ | −120,50 ₽',
      '000105 | 1 041,00 ₽ | 0,00 ₽','000119 | 8 200,32 ₽ | +30,10 ₽']},
    {style:'data', layout:'table', title:'Значения без вычислений', lines:[
      'Регион|План|Факт|Заметки','А & Б|28 400|12,5 млн ₽|< 1 %','Восток|0|0 ₽|нет данных',
      'Урал|4 200|1,6 млн ₽|=1+1','Север|12 720|7,3 млн ₽|+9 %']},
  ];
  const files = unzipSync(await exportDeck(slides));
  assert.equal(elements(xml(files['ppt/presentation.xml']),'p:sldId').length, slides.length);
  for (const [i,slide] of slides.entries()) {
    const doc = xml(files['ppt/slides/slide'+(i+1)+'.xml']);
    const [frame] = elements(doc,'p:graphicFrame');
    assert.equal(elements(frame,'a:tbl').length,1);
    const rows = elements(frame,'a:tr'), cols = elements(frame,'a:gridCol');
    const actual = rows.map(row => elements(row,'a:tc').map(cell =>
      elements(cell,'a:t').map(node => node.textContent).join('').replaceAll('\u00a0',' ')));
    assert.deepEqual(actual,slide.lines.map(line => line.split('|').map(cell => cell.trim())));
    assert.equal(cols.length,actual[0].length);
    assert.ok(elements(frame,'a:rPr').every(node => +node.getAttribute('sz') >= 1700));
    assert.ok(elements(rows[0],'a:rPr').every(node => node.getAttribute('b') === '1'));
    const [off] = elements(frame,'a:off'), [ext] = elements(frame,'a:ext');
    const x = +off.getAttribute('x'), y = +off.getAttribute('y');
    const w = +ext.getAttribute('cx'), h = +ext.getAttribute('cy');
    assert.ok(x > 0 && y > 0 && x+w <= 12192000 && y+h <= 6858000);
    assert.ok(Math.abs(cols.reduce((sum,col) => sum + +col.getAttribute('w'),0) - w) < 3);
    assert.ok(Math.abs(rows.reduce((sum,row) => sum + +row.getAttribute('h'),0) - h) < 3);
    const notes = xml(files['ppt/notesSlides/notesSlide'+(i+1)+'.xml']);
    assert.equal(elements(notes,'a:t')[0].textContent,slide.lines.join('\n'));
  }
  assert.ok(!Object.keys(files).some(path => path.endsWith('.xlsx')));
});

test('malformed, incomplete or oversized tables fall back to all the original text', async () => {
  const slides = [
    ['А | Б','1 | 2'],
    ['А | Б','1 | 2','3 | 4','5 | 6','7 | 8','9 | 10'],
    ['Нет колонок','Пример 1','Пример 2'],
    ['А | Б','1 | 2','3 | 4 | 5'],
    ['А | Б | В','1 | | 2','3 | 4 | 5'],
    ['| А | Б |','| 1 | 2 |','| 3 | 4 |'],
    ['А | Б',':--- | ---:','1 | 2'],
    ['А | Б | В | Г | Д','1|2|3|4|5','6|7|8|9|10'],
    ['А | Б','1 | 2','3 | ' + 'W'.repeat(50)],
  ].map(lines => ({layout:'table',title:'Текст',lines}));
  slides.push({title:'Сохранить формат',layout:'statement',lines:['А | Б','1 | 2','3 | 4']});
  const files = unzipSync(await exportDeck(slides));
  assertTextLayout(files,slides);
  for (let i=1; i<=slides.length; i++) {
    assert.equal(elements(xml(files['ppt/slides/slide'+i+'.xml']),'a:tbl').length,0);
  }
});

test('the exporter accepts over 60 slides but refuses unreadable overflow without disclosing text', async () => {
  const items = Array.from({length:61}, (_,i) => ({title:'План ' + i, lines:['Обзор','Вывод']}));
  const files = unzipSync(await exportDeck(items));
  assert.equal(elements(xml(files['ppt/presentation.xml']), 'p:sldId').length, items.length);
  await assert.rejects(exportDeck([items[0], {title:'Секрет', lines:['Секрет '.repeat(800)]}]),
    error => error instanceof RangeError && /слайде 2/.test(error.message) && !error.message.includes('Секрет'));
});
