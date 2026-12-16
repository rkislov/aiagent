import test from 'node:test';
import assert from 'node:assert/strict';
import {checkAnswer, criteriaFor, duration, highlights, totals} from './studio-compare.js';
import {examples,trialRequest} from './studio-test.js';

const row = (model,ms,input,currency='USD')=>{
  const usage={input_tokens:1000, output_tokens:500,total_tokens:1500};
  return {plan:{model,estimate:usage}, rate:input===null?null:{input,output:2,currency},
    data:{duration_ms:ms,usage}};
};

test('Whole phrases respect boundaries, alternatives and Cyrillic. Duplicate rules count once.', ()=>{
  const criteria={phrases:'Риск\nсчет   на оплату\nСМЕТА | смету\nсмету | смета\n | ',tool:'office_create'};
  const data={answer:'Безрисковый. **Счёт** на\nоплату, смету.',calls:[{name:'office_create',available:false}]};
  assert.deepEqual(checkAnswer(data,criteria).map(c=>c.passed),[false,true,true,false]);
  data.calls[0].available=true;
  assert.equal(checkAnswer(data,criteria).at(-1).passed,true);
  assert.deepEqual(checkAnswer(data,criteriaFor('своя задача')),[]);
  assert.equal(checkAnswer(data,criteriaFor(examples['Документ']))[0].passed,true);
  const contract=checkAnswer({answer:'**Риски**. Менять цену по соглашению сторон.',calls:[]},criteriaFor(examples['Договор']));
  assert.equal(contract.length,3);
  assert.ok(contract.every(c=>c.passed));
});

test('Comparison totals preserve currencies, unknown tariffs and estimates and exclude demo traffic', ()=>{
  const rows=[row('a',1,1),row('b',2,1,'RUB'),row('c',3,null),row('d',4,4)];
  rows[3].plan.demo=true;
  rows[0].data.usage.estimated=true;
  assert.deepEqual(totals(rows),{tokens:4500,unknown:1,estimated:true,amounts:[['USD',.002],['RUB',.002]]});
  assert.equal(highlights(rows).cheapest,undefined);
  assert.equal(highlights(rows.slice(0,2)).cheapest,undefined);
  const quotes=rows.slice(0,2).map(({plan,rate})=>({plan,rate}));
  assert.equal(totals(quotes).tokens,3000);
});

test('Rank only real responses, avoid ties, and never treat a missing price as free', ()=>{
  const rows=[row('a',2500,2),row('b',360,3),row('c',700,4)];
  assert.deepEqual(highlights(rows),{fastest:'b',cheapest:'a'});
  rows[2].data.duration_ms=360;
  rows[2].data.usage={input_tokens:null,output_tokens:null,total_tokens:3000};
  assert.equal(highlights(rows).fastest,undefined);
  assert.equal(highlights(rows).cheapest,undefined);
  rows[2].plan.demo=true;
  rows[0].data=null;
  assert.deepEqual(highlights(rows),{});
  assert.equal(duration(432),'432 мс');
  assert.equal(duration(2150),'2,15 с');
});

test('Parallel test requests have independent cancellation IDs and signals', async()=>{
  const paths=[];
  const request=()=>trialRequest(async(path,options)=>paths.push([path,options.body]));
  const a=request(), b=request();
  assert.notEqual(a.request_id,b.request_id);
  await a.stop();
  a.abort.abort();
  assert.equal(b.abort.signal.aborted,false);
  assert.deepEqual(paths,[['/studio/run/'+a.request_id+'/cancel','{}']]);
});
