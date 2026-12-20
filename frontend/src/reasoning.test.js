import test from 'node:test';
import assert from 'node:assert/strict';
import {reasoningControl, reasoningMenu, supportsRouteEffort} from './reasoning.js';

const workspace = {reasoning_options:{
  'openai:gpt-5.5':['auto','none','low','medium','high','xhigh'],
  'openai:gpt-6.3-astra':['auto','low','medium','high','xhigh','max'],
  'local:qwen':['none','medium'],
}};
const choose = (model, selection) => reasoningControl({workspace, model, selection});

test('default to task-based effort and retain explicit choices only for the current model', () => {
  const model = 'openai:gpt-5.5';
  assert.equal(choose(model).request, 'auto');
  for (const value of workspace.reasoning_options[model]) {
    assert.equal(choose(model, {model, value}).request, value);
  }
  const astra = 'openai:gpt-6.3-astra';
  assert.equal(choose(astra, {model, value:'high'}).request, 'auto');
  assert.equal(choose(astra, {model:astra, value:'none'}).request, 'auto');
  assert.equal(choose(astra).options.includes('none'), false);
  assert.equal(choose('openai:chat-latest', {model, value:'high'}), null);
});

test('auto model selection offers a sorted union from active, eligible candidates', () => {
  const candidates = [
    {reasoning_options:['auto','none','medium','high','max']},
    {reasoning_options:['auto','low','medium','high'], trusted:true},
    {reasoning_options:['xhigh'], trusted:true, paused:true},
    {reasoning_options:[],trusted:true},
  ];
  const policy = {workspace,candidates,routing:{},selection:{model:'auto',value:'max'}};
  assert.deepEqual(reasoningControl(policy).options, ['auto','none','low','medium','high','max']);
  assert.equal(reasoningControl(policy).request, 'max');
  assert.deepEqual(candidates.filter(row=>supportsRouteEffort(row,'max')), [candidates[0]]);
  assert.ok(candidates.every(row=>supportsRouteEffort(row,'auto')));
  policy.routing.trusted_only=true;
  assert.deepEqual(reasoningControl(policy).options, ['auto','low','medium','high']);
  assert.equal(reasoningControl(policy).request, 'auto');
  assert.equal(reasoningControl({...policy, candidates:[]}), null);
});

test('binary controls preserve the model default and use booleans with older servers', () => {
  const model = 'local:qwen';
  const legacy = {workspace:{reasoning_models:[model]}, model};
  assert.deepEqual(choose(model).options, ['default','none','medium']);
  for (const [value, flag] of [['default',null],['none',false],['medium',true]]) {
    const selection = {model, value};
    assert.equal(choose(model,selection).request, value==='default' ? null : value);
    assert.equal(reasoningControl({...legacy,selection}).request,flag);
    const auto = {...legacy, routing:{}, candidates:[{reasoning:true}], selection:{model:'auto',value}};
    assert.equal(reasoningControl(auto).request,flag);
    assert.ok(supportsRouteEffort(auto.candidates[0],flag));
    assert.equal(supportsRouteEffort({reasoning:false},flag),flag==null);
  }
});

test('fixed level stays visible without sending effort or silently switching a model', () => {
  const model='openai:chat-latest', mini='openai:gpt-5.4-mini', other='other:alt';
  const options=['auto','none','medium','high'];
  const props={workspace:{reasoning_fixed:{[model]:'medium'},reasoning_options:{
    ...workspace.reasoning_options, [mini]:options, [other]:options}},
    model, selection:{model,value:'high'}, models:[model,other,'openai:gpt-5.5',mini],
    candidates:[{model:'openai:gpt-5.5',paused:true}], changeModel:()=>assert.fail('automatic switch')};
  const menu=reasoningMenu(props);
  assert.equal(menu.value,'medium');
  assert.equal(menu.request,null);
  assert.deepEqual(menu.options,[]);
  assert.deepEqual(menu.alternatives,[mini]);
  assert.equal(reasoningMenu({...props,model:mini}).request,'auto');
  assert.deepEqual(reasoningMenu({...props,pinned:true}).alternatives,[]);
  assert.deepEqual(reasoningMenu({...props,changeModel:null}).alternatives,[]);
  assert.deepEqual(reasoningMenu({...props,models:[model,other]}).alternatives,[]);
  assert.equal(reasoningMenu({...props,model:'other:legacy'}).value,'unavailable');
  assert.equal(reasoningMenu({...props,routing:{trusted_only:true}}).value,'unavailable');
});

test('DeepSeek only displays selectable levels and defaults to automatic effort', () => {
  for (const model of ['deepseek:deepseek-flash','deepseek:deepseek-v4-pro']) {
    const options=['auto','none','low','high','max'];
    const props={workspace:{reasoning_options:{[model]:options}},model};
    assert.deepEqual(reasoningMenu(props).options,options);
    for (const value of [...options,'medium','xhigh']) {
      assert.equal(reasoningMenu({...props,selection:{model,value}}).request,options.includes(value)?value:'auto');
    }
  }
});
