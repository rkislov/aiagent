import {test} from 'node:test';
import assert from 'node:assert/strict';
import {api, readJson, startChat} from './api-response.js';

const page = '<!DOCTYPE html><body>secret gateway data</body>';
const safe = error => !/secret|DOCTYPE|Unexpected token|<body>|SyntaxError/i.test(error.message);

test('HTTP errors include status and advice without disclosing HTML or malformed bodies',async()=>{
  for (const [status,advice] of [[401,/войдите/i],[403,/доступ/i],[429,/подождите/i],[502,/шлюз/i],[503,/временно/i],[504,/шлюз/i]]) {
    for (const body of [page,'plain text secret','{"secret":','']) {
      const response = new Response(body,{status});
      await assert.rejects(readJson(response),error=>error.status===status && error.message.includes('HTTP '+status)
        && safe(error) && advice.test(error.message) && error.retryable===(status>=429));
    }
  }
});

test('Retry-After accepts seconds and HTTP-date, and ignores invalid values',async t=>{
  const now=Date.parse('2026-12-01T10:00:00Z');
  t.mock.method(Date,'now',()=>now);
  for (const [header,ms] of [['9',9000],['0',0],['-10',undefined],['NaN',undefined],
      [new Date(now+123000).toUTCString(),123000],[new Date(now-4000).toUTCString(),0]]) {
    const response=new Response(page,{status:429,headers:{'Retry-After':header,'Content-Type':'text/html'}});
    await assert.rejects(readJson(response),e=>e.retryAfterMs===ms && safe(e));
  }
});

test('keeps actionable server details, removes unsafe validation input and HTML errors', async()=>{
  await assert.rejects(readJson(Response.json({detail:'Проверьте выбранную папку'},{status:400})),/выбранную папку/);
  await assert.rejects(readJson(Response.json({detail:[{input:page,msg:'Слишком длинное имя'}]},{status:422})),
    e=>safe(e)&&/длинное имя/.test(e.message));
  await assert.rejects(readJson(Response.json({detail:page},{status:500})),safe);
  const permissions={network:['example.invalid']};
  await assert.rejects(readJson(Response.json({detail:{confirmation_required:true,permissions}},{status:409})),
    e=>e.permissions.network[0]===permissions.network[0]);
});

test('generic API handles valid JSON, no content and gateway pages including a false 200',async t=>{
  const replies=[Response.json([{id:1}]),new Response(null,{status:204}),new Response(page),
    new Response('{"invalid":'),new Response('{}',{headers:{'Content-Type':'text/html; charset=utf-8'}})];
  t.mock.method(globalThis,'fetch',async()=>replies.shift());
  assert.deepEqual(await api('/items'),[{id:1}]);
  assert.equal(await api('/item',{method:'DELETE'}),null);
  while (replies.length) await assert.rejects(api('/items'),e=>e.status===200 && safe(e) && !e.retryable);
});

test('chat will not replay a POST, accept HTML, missing run ID, redirects or an invalid launch receipt',async t=>{
  const redirected=Response.json({run_id:'otherwise-valid'});
  Object.defineProperty(redirected,'redirected',{value:true});
  const replies=[new Response(page,{status:429}),new Response(page),new Response('{bad'),Response.json({}),
    Response.json({run_id:'../other'}),new Response(null,{status:204}),new Response(null,{status:307}),
    {type:'opaqueredirect',status:0,headers:new Headers()},redirected,new Response(page,{status:504})];
  const sent=[];
  t.mock.method(globalThis,'fetch',async (path,options)=>{
    sent.push([path,options.method,options.redirect]);
    return replies.shift();
  });
  const expected=replies.length;
  for(let i=0;i<expected;i++){
    const status=replies[0].status;
    await assert.rejects(startChat({message:'hello'}),error=>error.status===status && safe(error)
      && (status===429 || error.message.includes('Задания')));
    assert.equal(sent.length,i+1);
    assert.deepEqual(sent[i],['/api/chat','POST','manual']);
  }
});

test('supports valid polling receipts and SSE, propagates aborts',async t=>{
  const job={run_id:'ab_12',session_id:'cd_34'};
  const stream=new Response('data: {"type":"done"}',{headers:{'Content-Type':'text/event-stream; charset=utf-8'}});
  const replies=[Response.json(job),stream];
  t.mock.method(globalThis,'fetch',async()=>{
    if(!replies.length)throw new DOMException('Aborted','AbortError');
    return replies.shift();
  });
  assert.deepEqual(await startChat({}),{job});
  assert.equal((await startChat({})).stream,stream);
  await assert.rejects(startChat({}),e=>e.name==='AbortError');
});
