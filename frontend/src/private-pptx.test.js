import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser} from '@xmldom/xmldom';
import {strFromU8, unzipSync} from 'fflate';
import {exportDeck} from './private-pptx.js';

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
  for (const [name, file] of Object.entries(files)) {
    if (name.endsWith('.rels')) assert.doesNotMatch(strFromU8(file), /TargetMode="External"/);
    assert.doesNotMatch(name, /^ppt\/media\/.+/);
  }
  for (const [i, slide] of slides.entries()) {
    const doc = xml(files['ppt/slides/slide' + (i + 1) + '.xml']);
    const text = elements(doc, 'a:t').map(node => node.textContent).join('');
    assert.equal(text, [slide.title, ...slide.lines].join(''));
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
});

test('the exporter accepts over 60 slides but refuses unreadable overflow without disclosing text', async () => {
  const items = Array.from({length:61}, (_,i) => ({title:'План ' + i, lines:['Обзор','Вывод']}));
  const files = unzipSync(await exportDeck(items));
  assert.equal(elements(xml(files['ppt/presentation.xml']), 'p:sldId').length, items.length);
  await assert.rejects(exportDeck([items[0], {title:'Секрет', lines:['Секрет '.repeat(800)]}]),
    error => error instanceof RangeError && /слайде 2/.test(error.message) && !error.message.includes('Секрет'));
});
