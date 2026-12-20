import test from 'node:test';
import assert from 'node:assert/strict';
import {detectPrivateEntities} from '../src/privacy-ner.mjs';
import {createDraft} from '../src/privacy.mjs';

test('local detector returns source spans, with context distinguishing a brand from a supplier',()=>{
  assert.deepEqual(detectPrivateEntities('Проект Альтаир.'),[{kind:'PRIVATE',value:'Альтаир'}]);
  assert.deepEqual(detectPrivateEntities('Поставщик Альтаир.'),[{kind:'ORG',value:'Альтаир'}]);
  assert.deepEqual(detectPrivateEntities('Представитель Борис Соколов.'),[{kind:'PERSON',value:'Борис Соколов'}]);
  assert.deepEqual(detectPrivateEntities('Стороны согласовали цену договора. Срок оплаты 30 дней. ГК РФ.'),[]);
});

test('context, rules and a trusted annotation are combined without altering dates or repeated names',()=>{
  const text='Договор № 15 от 15 декабря. Директор Иван Петров. Иван Петров. Проект «Багрянец». '+
    'СНИЛС 123-456-789 01, паспорт 45 12 № 999923, г. Курск, ул. Сказочная, д. 5, кв. 8. Секрет-12.';
  const draft=createDraft('Проверить Багрянец',text,[{kind:'PRIVATE',value:'Секрет-12'}]);
  const {task,document}=draft.preview();
  assert.doesNotMatch(task+document,/Иван|Петров|Багрянец|123-456|999923|Сказочная|кв\. 8|Секрет-12/);
  assert.match(document,/от 15 декабря/);
  const names=document.match(/\[\[AIA-\w+-PERSON-\d+\]\]/g);
  assert.equal(names.length,2);
  assert.equal(names[0],names[1]);
  assert.equal(draft.restore(document),text);
  assert.equal(draft.restore(task),'Проверить Багрянец');
});
