import test from 'node:test';
import assert from 'node:assert/strict';
import {parseTemplate} from './prompt-fields.js';

test('fields are deduplicated and input is not reinterpreted',()=>{
  const t=parseTemplate('Для {{ Кому }} — {{Вид:Word|PDF}}, {{Кому}}');
  assert.deepEqual(t.fields,[['Кому',[]],['Вид',['Word','PDF']]]);
  assert.equal(t.render(new Map([['Кому','{{Вид}}'],['Вид','PDF']])),'Для {{Вид}} — PDF, {{Вид}}');
});
test('invalid fields are rejected',()=>{
  for (const text of ['{{}}','{{a:b|}}','{{a:x|y}}{{a:z|y}}','{{unfinished']) assert.throws(()=>parseTemplate(text));
});
