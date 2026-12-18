import test from 'node:test';
import assert from 'node:assert/strict';
import {filterTemplates} from './template-catalog.js';

const tester = {
  id:'software_tester', title:'Тестировщик', category:'Разработка',
  guides:[{name:'test-plan',description:'Проверка требований и отчётов'}],
  tools:[{name:'git_repository',title:'Чтение репозиториев'}],
};
const writer = {id:'technical_writer',title:'Технический автор',category:'Разработка',
  input:'Черновик',result:'Инструкция',guides:[],tools:[]};
const classic = {id:'inbox_triage',title:'Разбор входящих',category:'Офис',input:'Письма',result:'Приоритеты'};
const items = [tester, writer, classic];

test('filter templates by role, guide and tool metadata, including cross-field queries',()=>{
  for (const query of ['SOFTWARE_TESTER','software tester','тестировщик','test-plan','test plan',
    'требований','отчетов','git_repository','Git Repository','чтение репо','тестировщик git']) {
    assert.deepEqual(filterTemplates(items,'',query),[tester],query);
  }
});

test('category and legacy searches keep catalog order with empty or absent metadata',()=>{
  assert.deepEqual(filterTemplates(items,'',' '),items);
  assert.deepEqual(filterTemplates(items,'Разработка',''),[tester,writer]);
  assert.deepEqual(filterTemplates(items,'Офис','git'),[]);
  assert.deepEqual(filterTemplates(items,'','черновик'),[writer]);
  assert.deepEqual(filterTemplates(items,'','приоритеты'),[classic]);
  assert.deepEqual(filterTemplates(items,'','undefined'),[]);
});
