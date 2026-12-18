import test from 'node:test';
import assert from 'node:assert/strict';
import {isPresentationTask, presentationBrief, presentationTask, profileFor, profiles} from './presentation-profiles.js';
import {deckPlan, deckAnswer, deckInstruction, makePowerPoint} from './private-powerpoint.js';

test('brief, not filenames, drives the scenario and format',()=>{
  for (const [task,id] of [
    ['Собери презентацию об изменении выручки по кварталам','data'],
    ['Подготовь учебные слайды для новичков','training'],
    ['Собери слайды для инвестора','pitch'],
    ['Создай креативную презентацию','creative'],
    ['Сверстай презентацию про путь команды','story'],
    ['Верни файл .pptx для директора','executive'],
    ['Презентация на 6 слайдов для руководства','executive'],
    ['Нарисуй презентацию\n\nПрикреплённые файлы\nинвесторы.pptx','executive'],
  ]) {
    assert.equal(isPresentationTask(task),true,task);
    assert.equal(deckPlan(task,[]).style,id,task);
  }
  assert.equal(isPresentationTask('Как оформить презентацию?'),false);
  assert.equal(isPresentationTask('Покажи список ошибок в слайдах'),false);
  assert.equal(isPresentationTask('Создай презентацию на 0 слайдов'),true);
  assert.throws(()=>deckPlan('Создай презентацию на 0 слайдов',[]),/положительное/);
});

test('manual selection overrides competing cues without copying private data into the instructions',()=>{
  const question='Презентация на 6 слайдов для инвесторов по материалам Каштан';
  for (const profile of profiles) {
    const task = presentationTask(question,profile.id);
    assert.equal(presentationBrief(task),question);
    assert.equal(profileFor(task).id,profile.id);
    const plan = deckPlan(task,[{text:'секрет Каштан'}]);
    assert.deepEqual(plan,{style:profile.id,count:6});
    const instructions=deckInstruction(plan);
    assert.ok(instructions.includes(profile.direction));
    assert.match(instructions,/ровно 6/);
    assert.doesNotMatch(instructions,/Каштан/);
    assert.equal(deckPlan(presentationTask('',profile.id),[]).style,profile.id);
  }
  assert.equal(presentationTask(question,'auto'),question);
  assert.equal(presentationTask(question,'bad'),question);
  assert.equal(deckInstruction(null),'');
  assert.doesNotMatch(deckInstruction({style:'Каштан'}),/Каштан/);
});

test('layout hints stay local and restored text cannot create a new chart or slide', async t=>{
  const answer = [
    '# Название\n- Коротко о главном',
    '# [этапы] План\n- Март — старт\n- Апрель — сдача',
    '# [Сравнение] Выбор\n- Один\n- Два',
    '# [диаграмма] Динамика\n- Январь — 20 %\n- Февраль — 30 %',
    '# [диаграмма] Данные\n- СЕКРЕТ\n- Б — 10 %',
    '# [число] Показатель\n- 85 % заявок',
    '# [вывод] Решение\n- Пример',
  ].join('\n---\n');
  const {text,layouts}=deckAnswer(answer);
  assert.doesNotMatch(text,/\[(этапы|сравнение|диаграмма|число|вывод)\]/i);
  assert.equal(deckAnswer('# [Тема] Отчёт').text,'# [Тема] Отчёт');
  let pages;
  const old=globalThis.Worker;
  t.after(()=>{if(old) globalThis.Worker=old; else delete globalThis.Worker;});
  globalThis.Worker=class {
    postMessage(slides){pages=slides;this.onmessage({data:new Uint8Array([80,75,3,4])});}
    terminate(){}
  };
  const secret='А — 10 %\n---\n# [вывод] Текст';
  await makePowerPoint({count:7,style:'story'},text,{restore:s=>s.replace('СЕКРЕТ',secret)},new AbortController().signal,layouts);
  assert.deepEqual(pages.map(p=>p.layout),['auto','timeline','compare','chart','text','metric','statement']);
  assert.ok(pages.every(p=>p.style==='story'));
  assert.equal(pages[4].lines[0],secret);
});

test('private table accepts both the compact protocol and a Markdown table with an explicit hint',()=>{
  const marked = '# [таблица] Сроки\n| Пакет | Дней |\n|:-----|-----:|\n| Склад | 12 |\n| Сервис | 5 |';
  const compact = '# [таблица] Сроки\n- Пакет | Дней\n- Склад | 12\n- Сервис | 5';
  const parsed = deckAnswer(marked);
  assert.deepEqual(parsed,deckAnswer(compact));
  assert.deepEqual(parsed.layouts,['table']);
  assert.ok(!parsed.text.includes('[таблица]'));
  assert.equal(deckAnswer('# Заголовок\n- Пункт\u000Bфакт_x000B_детали').text,'# Заголовок\n- Пункт факт детали');
});
