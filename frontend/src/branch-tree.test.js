import {test} from 'node:test';
import assert from 'node:assert/strict';
import {branchRows} from './branch-tree.js';

const nodes = [
  {id:'root', agent:'lawyer', title:'Архив'},
  {id:'nested', parent:'root', title:'Расчёт'},
  {id:'new', parent:'root', parent_agent:'lawyer', title:'Анализ'},
  {id:'root', parent:'root', parent_agent:'lawyer', title:'Ответ'},
  {id:'other', parent:'root', title:'Задачи'},
];

test('preserves sibling order and distinguishes agent IDs from chat IDs', () => {
  assert.deepEqual(branchRows(nodes).map(x=>[x.title,x.depth]), [
    ['Архив',0], ['Анализ',1], ['Ответ',1], ['Расчёт',2], ['Задачи',2],
  ]);
});
test('search keeps parent path and normalizes Russian spelling', () => {
  assert.deepEqual(branchRows(nodes, '  РАСЧЕТ ').map(x=>x.title), ['Архив','Ответ','Расчёт']);
  assert.deepEqual(branchRows(nodes, 'absent'), []);
});
test('handles deep branches without recursion', () => {
  const chain = Array.from({length:2000}, (_,i)=>({id:String(i),parent:i?String(i-1):null,title:String(i)}));
  assert.equal(branchRows(chain, '1999').at(-1).depth,1999);
});
