import assert from 'node:assert/strict';
import test from 'node:test';
import {createDraft, prepare, TOKEN} from '../src/privacy.mjs';

const check = (input, detect) => prepare(null, {}, input, undefined, () => {}, detect);

test('a charter with missing spaces and embedded IDs is protected before annotation and analysis', async () => {
  const task = 'Проверь устав ООО «Маяк».';
  const document = 'ООО «Маяк»вправе заключать сделки. ИНН1234567890. Код 99123456789088.';
  const seen = [];
  const draft = await check({task, document}, async text => {seen.push(text); return [];});
  assert.equal(seen.length, 2);
  for (const text of [...seen, draft.payload().message]) {
    assert.doesNotMatch(text.replace(TOKEN, ''), /Маяк|1234567890|99|88/);
  }
  assert.match(draft.preview().document, /\]\]вправе заключать сделки/);
  assert.equal(draft.restore(draft.preview().task), task);
  assert.equal(draft.restore(draft.preview().document), document);
});

test('trusted-first sees original blocks, then all rules and previous private values protect analysis', async () => {
  const task = 'Проверь устав ООО «Маяк» и код КОД-АБ.';
  const document = 'ООО «Маяк»вправе. Контакт manager@example.test, проект Буква и КОД-АБ.';
  const seen = [];
  const draft = await check({task, document, trustedFirst: true, protectedValues: ['КОД-АБ', 'Постороннее']}, async text => {
    seen.push(text);
    return text.includes('Буква') ? [{kind: 'PRIVATE', value: 'Буква'}] : [];
  });
  assert.deepEqual(seen, [task, document]);
  assert.doesNotMatch(draft.payload().message, /Маяк|manager|Буква|КОД-АБ/);
  assert.equal(draft.restore(draft.preview().task), task);
  assert.equal(draft.restore(draft.preview().document), document);
  assert.ok(!draft.unusedValues('').includes('Постороннее'));
});

test('overlapping annotations, self-overlap and manual edits preserve exact original text', () => {
  const document = 'Первая Вторая Третья; абаба; abc.abc; код.';
  const draft = createDraft('Проверка', document, [
    {kind:'ORG', value:'Первая Вторая'}, {kind:'PERSON', value:'Вторая Третья'}, {kind:'PRIVATE', value:'аба'},
  ]);
  assert.equal(draft.preview().count, 2);
  const protectedValues = draft.protectedValues();
  for (const value of ['Первая Вторая', 'Вторая Третья', 'Первая Вторая Третья', 'абаба', 'аба']) {
    assert.ok(protectedValues.includes(value));
  }
  const original = draft.preview().document.match(TOKEN);
  draft.conceal('abc.');
  draft.conceal('код');
  assert.match(draft.payload().message, /\]\]abc;/);
  assert.doesNotMatch(draft.payload().message, /Первая|Вторая|Третья|аб|код/);
  assert.deepEqual(draft.preview().document.match(TOKEN).slice(0, 2), original);
  assert.throws(() => draft.conceal('PRIVATE'), /не найден/);
  assert.equal(draft.restore(draft.preview().document), document);
});

test('the residual check does not create an identifier by joining spans across a marker', () => {
  const document = 'АА ББ и ААпропускББ';
  const draft = createDraft('Проверка', document, [
    {kind:'PRIVATE', value:'АА ББ'}, {kind:'PRIVATE', value:'пропуск'},
  ]);
  assert.match(draft.payload().message, /АА\[\[AIA-.*\]\]ББ/);
  assert.equal(draft.restore(draft.preview().document), document);
});

test('restoration shares unique used values in response order, preserving case and ignoring omitted ones', () => {
  const draft = createDraft('Проверь', 'ООО «Маяк», ООО «МАЯК», ООО «Маяк», info@example.test.');
  const [first, second, repeat] = draft.preview().document.match(TOKEN);
  assert.equal(first, repeat);
  assert.notEqual(first, second);
  const answer = [second, first, second].join(' ');
  assert.deepEqual(draft.restorationEntries(answer), [
    {token:second, value:'ООО «МАЯК»'}, {token:first, value:'ООО «Маяк»'},
  ]);
  assert.equal(draft.restore(answer), 'ООО «МАЯК» ООО «Маяк» ООО «МАЯК»');
  assert.deepEqual(draft.unusedValues(answer), ['info@example.test']);
  assert.deepEqual(draft.restorationEntries('Без меток'), []);
});

test('rejects foreign, truncated and altered markers before restoration or trusted annotation', async () => {
  const draft = createDraft('Проверь', 'Контакт info@example.test.');
  const [token] = draft.preview().document.match(TOKEN);
  for (const bad of [token.slice(0, -1), token.toLowerCase(), token.slice(2), '[[AIA-123456789ABC-ORG-5]]', '[[AiA-000000000000-OrG-5]]']) {
    assert.throws(() => draft.restorationEntries(token + ' ' + bad), /метк/);
    assert.throws(() => draft.restore(bad), /метк/);
  }
  await assert.rejects(check({task:'Проверь', document:token.toLowerCase(), trustedFirst:true},
    () => assert.fail('Unexpected disclosure')), /другого сеанса/);
});

test('very long hidden targets remain private even beyond regexp size limits', async () => {
  const target = 'https://docs.example.test/ops?q=' + 'Я'.repeat(10000);
  const document = 'Документ (' + target + ').';
  const draft = await check({task:'Проверь', document, linkTargets:[target]}, async block => {
    assert.doesNotMatch(block, /docs|Я/);
    return [];
  });
  assert.doesNotMatch(draft.payload().message, /docs|Я/);
  assert.equal(draft.restore(draft.preview().document), document);
});

test('a full 350-character value fits into at least one trusted block across a boundary', async () => {
  const value = 'Я'.repeat(350);
  const document = '🌿 '.repeat(2440) + value + ' конец.';
  const draft = await check({task:'Проверь', document, trustedFirst:true}, async block => {
    assert.ok(Array.from(block).length <= 5200);
    return block.includes(value) ? [{kind:'PRIVATE', value}] : [];
  });
  assert.doesNotMatch(draft.payload().message, /Я/);
  assert.equal(draft.restore(draft.preview().document), document);
});
