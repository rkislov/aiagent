import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {annotate,pack,unpack,fineTune,readExamples,mark,splitText,unsupportedCount} from './ner-model.js';

const reference=readExamples(readFileSync(new URL('../../tools/privacy-ner/holdout.jsonl',import.meta.url),'utf8'));
const initial={format:1,revision:0,weights:null};
const text='Встречу организовала Лидия Громова.';
const person={start:text.indexOf('Лидия'),value:'Лидия Громова',kind:'PERSON'};
const row={text,entities:[person],reviewed:true,source:1};

test('annotation preserves offsets, disallows overlap and treats imported labels as unreviewed',()=>{
  const marked=mark(text,[],person.start-1,text.length-1,'PERSON');
  assert.deepEqual(marked,[person]);
  assert.throws(()=>mark(text,marked,person.start,text.length,'ORG'));
  const [imported]=readExamples(JSON.stringify({...row,test:true}));
  assert.deepEqual(imported,{text,entities:marked,test:true});
  for(const entry of [{...person,kind:'OTHER'},{...person,start:0},{...person,value:'А'}])
    assert.throws(()=>readExamples(JSON.stringify({text,entities:[entry]})),/строке 1/);
  assert.throws(()=>readExamples(JSON.stringify({text:text+text,entities:[{...person,start:null}]})));
  const long='а'.repeat(1799)+'😀'+text;
  assert.equal(splitText(long).join(''),long);
  assert.equal(splitText(long)[1][0],'😀'[0]);
});

test('training starts at the active model, uses only reviewed rows and exports numeric parameters',async()=>{
  const {payload,trainBefore,trainAfter,blocked}=await fineTune([row],reference,initial);
  assert.equal(trainBefore.hits,0);
  assert.equal(trainAfter.hits,1);
  assert.equal(blocked,false);
  assert.deepEqual(annotate(text,unpack(payload)),[person]);
  assert.equal(payload.weights.length,798);
  assert.deepEqual(pack(unpack(payload)),payload.weights);
  assert.ok(Object.values(payload).flat().every(Number.isInteger));
  assert.throws(()=>unpack({...payload,weights:[12]}));
  assert.throws(()=>unpack({...payload,format:2}));
  const unreviewed={...row,entities:[],reviewed:false};
  const mixed=await fineTune([row,unreviewed],reference,initial);
  assert.deepEqual(mixed.payload,payload);
  const control={text:'Пример проверки.',entities:[],source:2,reviewed:true,test:true};
  const withTest=await fineTune([row,control],reference,initial);
  assert.deepEqual(withTest.payload.weights,payload.weights);
  assert.equal(withTest.control,1);
  const updated=await fineTune([row],reference,{...payload,revision:4});
  assert.equal(updated.trainBefore.hits,1);
  assert.equal(updated.payload.revision,4);
});

test('blocks regression, cancellation, unsupported spans, duplicates and overlapping controls',async()=>{
  const tune=(...rows)=>fineTune(rows,reference,initial);
  const wrong={text:'Компания Амур.',entities:[{start:9,value:'Амур',kind:'PRIVATE'}],reviewed:true};
  assert.equal((await tune(wrong)).blocked,true);
  await assert.rejects(tune({...row,reviewed:false}),/подтвердите/);
  await assert.rejects(tune(row,{...row,source:2,test:true}),/пересекаются/);
  await assert.rejects(tune(row,{...wrong,source:1,test:true}),/пересекаются/);
  await assert.rejects(tune(row,row),/одинаковые/);
  await assert.rejects(fineTune([row],reference,initial,AbortSignal.abort()),{name:'AbortError'});
  const partial={...row,entities:[{...person,value:'Лидия'}]};
  assert.equal(unsupportedCount(partial),1);
  await assert.rejects(tune(partial),/границы/);
});
