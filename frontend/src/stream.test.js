import {test} from 'node:test';
import assert from 'node:assert/strict';
import {pollDelay,readEvents,readPollingEvents} from './stream.js';
function response(chunks){return new Response(new ReadableStream({start(c){for(const text of chunks)c.enqueue(new TextEncoder().encode(text));c.close()}}),{headers:{'Content-Type':'text/event-stream'}})}
test('frames tolerate CRLF, chunks and a final frame without separator',async()=>{
 const events=[];await readEvents(response([': keepalive\r\n\r\ndata: {"type":"del','ta","text":"Привет"}\r\n\r\ndata:{"type":"done","content":"Привет"}']),e=>events.push(e));
 assert.deepEqual(events.map(e=>e.type),['delta','done']);assert.equal(events[1].content,'Привет');
});
test('premature end is explicit',async()=>{await assert.rejects(readEvents(response(['data: {"type":"session"}\n\n']),()=>{}),/прерван/)});
test('HTML rejection is explicit',async()=>{await assert.rejects(readEvents(new Response('<html>blocked</html>'),()=>{}),/неожиданный/)});

test('polling delivers confirmation and completed response',async(t)=>{
 const events=[];t.mock.method(globalThis,'fetch',async()=>new Response(JSON.stringify({events:[{type:'confirmation',id:'approval'},{type:'done',content:'ok'}],done:true}),{headers:{'Content-Type':'application/json'}}));
 await readPollingEvents('run',e=>events.push(e),new AbortController().signal);assert.deepEqual(events.map(e=>e.type),['confirmation','done']);
});
test('polling respects cancellation',async()=>{const c=new AbortController();c.abort();await assert.rejects(readPollingEvents('run',()=>{},c.signal),e=>e.name==='AbortError')});
test('polling recognizes the server acknowledgment of a stopped run',async(t)=>{
 const events=[];
 t.mock.method(globalThis,'fetch',async()=>new Response(JSON.stringify({events:[{type:'cancelled'}],done:true})));
 await readPollingEvents('run',e=>events.push(e),new AbortController().signal);
 assert.deepEqual(events,[{type:'cancelled'}]);
});

test('retries a lost cursor read without resending the turn or duplicating text',async t=>{
 const urls=[], states=[], events=[];
 t.mock.method(globalThis,'fetch',async (url,options)=>{
  urls.push(url);
  assert.equal(options.method,undefined);
  if(urls.length===2)throw new TypeError('offline');
  return new Response(JSON.stringify(urls.length===1?
    {cursor:4,events:[{type:'delta',text:'Hi'}],done:false}:
    {cursor:5,events:[{type:'done',content:'Hi'}],done:true}));
 });
 await readPollingEvents('id',e=>events.push(e.type),new AbortController().signal,{after:0,onReconnect:v=>states.push(v)});
 assert.deepEqual(urls,['0','4','4'].map(id=>'/api/chat/runs/id?after='+id+'&wait_ms=4000'));
 assert.deepEqual(events,['delta','done']);
 assert.deepEqual(states,[true,false]);
});

test('SSE hides malformed frames and terminal server pages, and accepts cancelled',async()=>{
 const events=[];
 await assert.rejects(readEvents(response(['data: <!DOCTYPE html>secret']),()=>{}),e=>e.status===200&&!/secret|DOCTYPE/.test(e.message));
 await readEvents(response(['data: {"type":"error","error":"<p>secret</p>"}']),e=>events.push(e));
 await readEvents(response(['data: {"type":"cancelled"}']),e=>events.push(e));
 assert.deepEqual(events.map(e=>e.type),['error','cancelled']);
 assert.doesNotMatch(events[0].error,/secret/);
});

test('polling uses time already spent on the server and reduces idle and hidden reads',()=>{
 assert.ok(pollDelay(0,0,false)>=1000/1.5);
 assert.equal(pollDelay(125,0,false),pollDelay(0,0,false)-125);
 assert.ok(pollDelay(0,3,false)>pollDelay(0,0,false));
 assert.ok(pollDelay(0,0,true)>pollDelay(0,3,false));
 assert.equal(pollDelay(4000,0,false),0);
});

test('private polls never replay consumed events, even for rate limits',async t=>{
 const urls=[];
 t.mock.method(globalThis,'fetch',async url=>{
   urls.push(url);
   return new Response('<html>secret</html>',{status:429,headers:{'Retry-After':'4'}});
 });
 await assert.rejects(readPollingEvents('private',()=>{},new AbortController().signal),e=>e.status===429&&e.retryAfterMs===4000);
 assert.deepEqual(urls,['/api/chat/runs/private']);
});

test('polling rejects incomplete batches before advancing the cursor or delivering partial events',async t=>{
 const batches=['<html>secret</html>','invalid','null','{}','{"done":false,"events":[]}',
  '{"events":[{"type":"delta"},null],"cursor":2,"done":false}'];
 const fetch=t.mock.method(globalThis,'fetch',async()=>new Response(batches.shift()));
 const controller=new AbortController();
 let delivered=0;
 const length=batches.length;
 while(batches.length){
   await assert.rejects(readPollingEvents('id',()=>delivered++,controller.signal,{after:0}),
    e=>e.status===200&&/истории/.test(e.message)&&!/secret|Unexpected token/.test(e.message));
 }
 assert.equal(delivered,0);
 assert.equal(fetch.mock.callCount(),length);
});

test('429 respects Retry-After on cursor polls and cancellation aborts the wait',async t=>{
 const controller=new AbortController(),delays=[];
 t.mock.method(globalThis,'setTimeout',(_,ms)=>{delays.push(ms);queueMicrotask(()=>controller.abort());});
 t.mock.method(globalThis,'fetch',async()=>new Response('blocked',{status:429,headers:{'Retry-After':'8'}}));
 await assert.rejects(readPollingEvents('id',()=>{},controller.signal,{after:0}),e=>e.name==='AbortError');
 assert.deepEqual(delays,[8000]);
});

test('a transient gateway page replays only the cursor read; access denial stops immediately',async t=>{
 const urls=[], states=[];
 t.mock.method(globalThis,'setTimeout',cb=>queueMicrotask(cb));
 t.mock.method(globalThis,'fetch',async url=>{
   urls.push(url);
   return new Response('<!DOCTYPE html>secret',{status:urls.length===1 ? 502 : 403});
 });
 await assert.rejects(readPollingEvents('id',()=>{},new AbortController().signal,{after:-1,onReconnect:v=>states.push(v)}),
   e=>e.status===403&&/403/.test(e.message)&&!/secret/.test(e.message));
 assert.deepEqual(urls,Array(2).fill('/api/chat/runs/id?after=-1&wait_ms=4000'));
 assert.deepEqual(states,[true]);
});
