import test from 'node:test';
import assert from 'node:assert/strict';
import {filterDocuments, versionPair} from './file-versions.js';

const base = {name:'График поставок.docx',id:'1',created:1};
const related = {...base,id:'2',original:'1',created:2};
const other = {...base,id:'3',created:3};

test('comparison candidates keep independent copies distinct and prioritise related versions',()=>{
  const files=[other,related,base,{id:'4',name:'Счёт марта.pdf'}];
  assert.deepEqual(filterDocuments(files,'1','  ПОСТАВОК грАФ  ',new Set(['1','2'])),[related,other]);
  assert.equal(filterDocuments(files,'2','счет',new Set())[0].id,'4');
  assert.equal(filterDocuments(files,'3','',new Set()).length,3);
  assert.equal(files[0],other);
});

test('direct parent wins even when both revisions have the same timestamp',()=>{
  const child={...related, created:base.created};
  for (const [a,b] of [[base,child],[child,base]]) assert.deepEqual(versionPair(a,b),[base,child]);
  assert.deepEqual(versionPair(related,other),[related,other]);
});
