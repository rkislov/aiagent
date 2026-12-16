import test from 'node:test';
import assert from 'node:assert/strict';
import {asRate, costText, defaultExample, examples, price, validateTest} from './studio-test.js';

const usage = {input_tokens:1000, output_tokens:500, total_tokens:1500};
const rate = {input:1.5,output:4,currency:'USD'};

test('Text rates support decimal commas and distinguish unset from a free model', ()=>{
  assert.deepEqual(asRate({...rate,input:'1,5'}),rate);
  for(const input of ['','  ',null,undefined,'1e4','1,0,1','Infinity','-0.1']) assert.equal(asRate({...rate,input}),null);
  assert.equal(asRate({...rate,currency:'BAD'}),null);
  assert.equal(price(usage,null),null);
  assert.equal(price(usage,asRate({...rate,input:0,output:'0'})),0);
});

test('Estimate uses input and output rates per million without rounding small costs to zero', ()=>{
  assert.equal(price(usage, rate),0.0035);
  assert.equal(costText(usage,rate),'0,0035 $');
  assert.match(costText(usage,{...rate,input:0.00001,output:0}),/^< /);
  assert.equal(price({total_tokens:1500},rate),null);
  assert.equal(price({total_tokens:1500},{...rate,input:4}),0.006);
});

test('Testing requires an actual task, valid settings and a configured model', ()=>{
  const agent={name:'lawyer',instructions:'Сверь даты',model:'demo:office',max_steps:10};
  const models=[agent.model];
  assert.equal(defaultExample(agent),'Договор');
  const message=examples[defaultExample(agent)];
  assert.equal(validateTest({agent,message},models),'');
  assert.ok(validateTest({agent,message:' '},models));
  assert.ok(validateTest({agent,message},[]));
  for (const patch of [{instructions:' '},{name:'Bad name'},{max_steps:0}])
    assert.ok(validateTest({agent:{...agent,...patch},message},models));
});
