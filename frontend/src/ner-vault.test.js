import test from 'node:test';
import assert from 'node:assert/strict';
import {createVault,openVault,sealVault} from './ner-vault.js';
import {fineTune} from './ner-model.js';

test('encrypted drafts preserve review status, controls, document grouping and position after reopening',async()=>{
  const text='Встречу организовала Лидия Громова.';
  const first={name:'training-name.pdf',part:1,source:'1-train',test:false,reviewed:true,
    text,entities:[{start:text.indexOf('Лидия'),value:'Лидия Громова',kind:'PERSON'}]};
  const rows=[first,{...first,part:2,reviewed:false,entities:[]},
    {...first,text:'Второй пример.',name:'test.pdf',source:'2-check',test:true,entities:[]}];
  const phrase='Sample-training-passphrase';
  const state={owner:'a'.repeat(32),revision:null};
  await assert.rejects(createVault('123'),/12/);
  const keys=await createVault(phrase);
  const envelope=await sealVault(keys,state,rows,1);
  assert.doesNotMatch(JSON.stringify(envelope),/Лидия|training-name|passphrase|reviewed|PERSON/);
  const opened=await openVault(phrase,envelope);
  assert.deepEqual(opened.rows,rows);
  assert.equal(opened.index,1);
  const trained=await fineTune(opened.rows,[],{format:1,revision:0,weights:null});
  assert.equal(trained.payload.reviewed,1);
  assert.equal(trained.control,1);
  const next=await sealVault(opened.session,envelope,rows,2);
  assert.equal(next.previous,envelope.revision);
  assert.notEqual(next.iv,envelope.iv);
  assert.notEqual(next.ciphertext,envelope.ciphertext);
  for(const changed of [{owner:'b'.repeat(32)},{revision:next.revision},{iv:next.iv},{ciphertext:next.ciphertext}])
    await assert.rejects(openVault(phrase,{...envelope,...changed}),/открыть набор/);
  await assert.rejects(openVault(phrase+'!',envelope),/открыть набор/);
});
