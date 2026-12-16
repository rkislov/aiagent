import test from 'node:test';
import assert from 'node:assert/strict';
import {answerDocument,artifactIndex,artifactTask,sourceFileName} from './artifact-library.js';

const wrap=(kind,text)=>'```'+kind+'\n'+text+'\n```';
const one={role:'assistant',messageId:8,text:wrap('table','A,B\nq,1')};
const q={role:'user',text:'Task',messageId:7};

test('a saved artifact replaces just its source chip, remaining blocks remain available',()=>{
  const text=one.text+'\n'+wrap('table','C,D\nz,2');
  const message={...one,text};
  const item={id:'a',kind:'table',title:'Second',message_id:8,block_index:1,version:2};
  const {byMessage,items,compact}=artifactIndex([message],[item]);
  assert.deepEqual(byMessage.get(8).map(x=>x.key),['a','8-0']);
  assert.equal(items.length,2);
  assert.equal(items[1].content,'A,B\nq,1');
  assert.equal(compact.size,0);
  assert.equal(artifactIndex([message],[]).items.length,2);
  assert.equal(artifactIndex([one],[]).compact.has(8),true);
});

test('the inventory skips private and incomplete answers, and uses the selected format without fences',()=>{
  const raw={role:'assistant',messageId:10,text:'# One\n---\n# Two',artifactKind:'presentation'};
  const list=artifactIndex([q,{...one,private:true},{...one,loading:true},{...one,messageId:null},raw],[]).items;
  assert.equal(list.length,1);
  assert.equal(list[0].kind,'presentation');
  assert.equal(list[0].content,raw.text);
  assert.equal(answerDocument({...one,private:true}),null);
  assert.equal(answerDocument(q),null);
  assert.equal(answerDocument(raw).kind,'markdown');
  assert.equal(answerDocument(raw).title,'One');
});

test('source export is inert and the explicit rewrite request retains whitespace',()=>{
  assert.equal(sourceFileName('../x.html','html'),'.. x.html.txt');
  assert.equal(sourceFileName('script.js','code'),'script.js.txt');
  assert.equal(sourceFileName('Данные','chart'),'Данные.json');
  assert.ok(artifactTask('Improve','  x\n').endsWith('  x\n'));
});
