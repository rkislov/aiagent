import test from 'node:test';
import assert from 'node:assert/strict';
import {answerAllowance, availableTokens, budgetStatus, contextTokens, estimateTokens} from './token-budget.js';

test('a dollar limit can stop a request but never reduces the available token count', () => {
  const user = {remaining:120};
  assert.deepEqual(budgetStatus({user,usd:{remaining:0.000001}}),{remaining:120,usdBlocked:false,blocked:false});
  assert.deepEqual(budgetStatus({user,usd:{remaining:0}}),{remaining:120,usdBlocked:true,blocked:true});
  assert.deepEqual(budgetStatus({usd:{remaining:0}}),{remaining:null,usdBlocked:true,blocked:true});
  assert.equal(budgetStatus({user:{remaining:0},usd:{remaining:5}}).blocked,true);
  assert.equal(budgetStatus({user}).blocked,false);
  assert.equal(budgetStatus(null).blocked,false);
});

test('the tightest remaining budget applies, including exhausted and unlimited scopes', () => {
  const limits = {user:{limit:0,remaining:80},project:{remaining:40},run:{remaining:100}};
  assert.equal(availableTokens(limits),40);
  assert.equal(availableTokens({...limits,project:null}),80);
  assert.equal(availableTokens({...limits,run:{remaining:0}}),0);
  assert.equal(availableTokens({user:{remaining:null},run:{remaining:null}}),null);
  assert.equal(availableTokens(null),null);
});

test('UTF-8 request estimate includes a response and context only when there is a draft', () => {
  const draft = 'Договор «Тест»';
  const context = contextTokens([{role:'user',text:'Вопрос'},{role:'assistant',text:'Ответ'}],'Инструкция');
  assert.ok(context > 0);
  assert.equal(estimateTokens({draft:' ',context}),0);
  const bytes = Buffer.byteLength(JSON.stringify({role:'user',content:draft}));
  assert.equal(estimateTokens({draft,context}),Math.ceil(bytes / 3) + 512 + context);
});

test('ordinary history ignores private, pending and approval records', () => {
  const history = [{role:'assistant',text:'Данные',private:true}, {role:'assistant',loading:true},
    {role:'confirmation',text:'Нужно подтверждение'}];
  assert.equal(contextTokens(history),0);
  assert.ok(contextTokens([...history,{role:'tool',output:{result:'Да'}}]) > 0);
});

test('server masking and team requests include additional calls without opening files', () => {
  const draft = 'Проверить';
  const file = {size:3000,arrayBuffer:() => assert.fail('Unexpected file read')};
  const base = estimateTokens({draft});
  assert.equal(estimateTokens({draft,files:[{local:file}],serverMask:true}),2 * (base + 1000) + 2 * answerAllowance);
  assert.equal(estimateTokens({draft,files:[file,file],contract:file}),3 * base + 3000);
  assert.ok(estimateTokens({draft:'',photos:1}) > base);
});

test('a partial estimate for private attachments counts the prompt but never blocks by file size',()=>{
  const draft='Проверить';
  const files=[{size:200*1024*1024,arrayBuffer:assert.fail},{local:{size:200*1024*1024}}];
  for(const serverMask of [false,true]){
    const expected=estimateTokens({draft,serverMask});
    assert.equal(estimateTokens({draft,files,serverMask,withoutFiles:true}),expected);
    assert.ok(estimateTokens({draft,files,serverMask})>expected);
    assert.ok(estimateTokens({draft:'',files,serverMask,withoutFiles:true})>0);
    assert.equal(budgetStatus({user:{remaining:expected-1}}).blocked,false);
    assert.equal(budgetStatus({user:{remaining:0}}).blocked,true);
  }
});

test('one-time guides count towards the main request only, including with a team',()=>{
  const guides=[{instruction_bytes:181},{instruction_bytes:12}];
  for(const plan of [{draft:'Проверь'},{draft:'Проверь',contract:{size:8192}}]) {
    assert.equal(estimateTokens({...plan,guides})-estimateTokens(plan),65);
  }
  assert.ok(estimateTokens({draft:'',guides})>=65);
});
