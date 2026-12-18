import test from 'node:test';
import assert from 'node:assert/strict';
import {parseDeck, requestedDeck} from './private-deck.js';

test('Deck intent requires an output request and ignores analysis of source presentations', () => {
  for (const task of [
    'Проанализируй только презентацию', 'Найди ошибки в pptx', 'Что тут можно улучшить?',
    'Сделай разбор презентации', 'Составь план презентации', 'Как сделать презентацию?',
    'Не делай презентацию', 'Как создать PPTX?', 'Не могу приложить, вот скрипт',
    'Check the slides', 'Write an outline for a presentation', 'How to make a presentation?',
    'Сделай таблицу сравнений', 'Проверь содержание на слайде 6', 'Сделай анализ PPTX',
    'Нужно проанализировать презентацию', 'Создай таблицу по презентации',
  ]) assert.equal(requestedDeck(task, 180), null, task);
  for (const task of ['Сделай pptx', 'Сделай из этого презентацию', 'Выдай файл .pptx',
    'Создай красивую презентацию', 'Make a PowerPoint presentation', 'Turn this into a slide deck']) {
    assert.deepEqual(requestedDeck(task), {count:null}, task);
  }
});

test('Requested slide counts override source counts and support large decks', () => {
  for (const task of ['Сохрани презентацию', 'Переделай презентацию', 'Оформи все слайды', 'Нужно переделать презентацию',
    'Save the presentation', 'Redesign the slide deck']) {
    assert.deepEqual(requestedDeck(task, 180), {count:180}, task);
  }
  for (const [task, count] of [
    ['Оформи все шесть слайдов', 6], ['Создай презентацию на 12 слайдов', 12],
    ['Сократи презентацию до трёх слайдов', 3], ['Сделай презентацию из двадцати двух слайдов', 22],
    ['Подготовь сто восемьдесят слайдов', 180], ['Переделай презентацию на 3 слайда', 3],
    ['Create a 180-slide presentation', 180], ['Make a twenty-one slide deck', 21],
    ['Create six slides for the 2026 meeting', 6], ['Сделай один слайд', 1],
    ['Собери презентацию, количество слайдов: 12', 12],
  ]) assert.deepEqual(requestedDeck(task, 8), {count}, task);
  for (const number of ['0','-1','1,5','2.3']) {
    assert.throws(() => requestedDeck('Создай презентацию на ' + number + ' слайдов'), /положительное/);
  }
});

test('Slide parser removes structural markup and image targets while keeping visible link labels', () => {
  const source = '## Слайд 1. **Итоги года**\r\n- **Выручка** выросла\r\n- [Отчёт](https://company.invalid/report)\r\n' +
    '![Картинка](https://cdn.invalid/image.png)\r\n---\r\n# Slide 2: _Планы_\r\n' +
    '- Запуск ![продукта](https://cdn.invalid/image.jpg)\r\n- https://cdn.invalid/chart.webp?q=1\r\n';
  assert.deepEqual(parseDeck(source, 2), [
    {title:'Итоги года',lines:['Выручка выросла','Отчёт']},
    {title:'Планы',lines:['Запуск']},
  ]);
  assert.deepEqual(parseDeck('# Цель\n- Сохранить сумму 1 200 ₽'), [{title:'Цель',lines:['Сохранить сумму 1 200 ₽']}]);
  const token = '[[AIA-0123456789AB-PERSON-1]]';
  assert.deepEqual(parseDeck('# **' + token + '**\n- Докладчики не могут приехать'), [
    {title:token,lines:['Докладчики не могут приехать']},
  ]);
});

test('No fallback slide for refusals, code, prose, malformed slides or mismatched counts', () => {
  const privateValue = 'ПримерЗакрытогоЗначения';
  for (const source of [
    '', privateValue, 'Не могу приложить, вот скрипт', '# Ответ\n- Я не могу приложить файл',
    '# Result\n- I cannot attach binary files', '# Код\n- from pptx import Presentation',
    '\x60\x60\x60python\nprint(123)\n\x60\x60\x60', 'Обзор\n# Название\n- Факт',
    '# Заголовок', '# Цель\n- Факт\n---', '# Цель\n- Факт\n# Вторая\n- Факт',
    '# План\n- Один\n- Два\n- Три\n- Четыре\n- Пять\n- Шесть',
    '# Первый\n- Факт\n---\n# Второй\n- ![image](https://example.invalid/x.png)',
  ]) {
    assert.throws(() => parseDeck(source), error => error.message && !error.message.includes(privateValue));
  }
  assert.throws(() => parseDeck('# Цель\n- ' + privateValue, 2), /число.*не совпадает/i);
});

test('Validation counts actual slide blocks without allocating the requested number', () => {
  const source = Array.from({length:180}, (_, i) => '# Слайд ' + (i + 1) + '. Раздел ' + (i + 1) + '\n- Факт').join('\n---\n');
  const pages = parseDeck(source, 180);
  assert.equal(pages.length, 180);
  assert.deepEqual(pages.at(-1), {title:'Раздел 180', lines:['Факт']});
  assert.throws(() => parseDeck(source, Number.MAX_SAFE_INTEGER), /не совпадает/);
  for (const value of [-1,0,1.5,NaN]) assert.throws(() => parseDeck(source,value), /положительное/);
});
