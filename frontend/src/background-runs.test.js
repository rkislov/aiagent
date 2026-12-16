import test from 'node:test';
import assert from 'node:assert/strict';
import {backgroundRows, runStatus, runDuration, runFiles} from './background-runs.js';

test('only the foreground task is hidden, waiting tasks surface first, and most recent results follow',()=>{
  const rows=[
    {id:'old',started:1,finished:3,done:true},
    {id:'foreground',started:11,phase:'thinking'},
    {id:'current',started:8,phase:'office_read'},
    {id:'finished',started:0,finished:12,done:true},
    {id:'approval',started:2,phase:'waiting'},
  ];
  const order=(busy)=>backgroundRows(rows,busy,'foreground').map(row=>row.id);
  assert.deepEqual(order(true),['approval','current','finished','old']);
  assert.deepEqual(order(false),['approval','foreground','current','finished','old']);
  assert.equal(rows[0].id,'old');
});

test('recovery, approvals, interrupted tasks and missing outcomes are distinct from success',()=>{
  assert.deepEqual(runStatus({phase:'queued'}),['queued','В очереди']);
  assert.deepEqual(runStatus({phase:'waiting'}),['waiting','Жду подтверждения']);
  assert.deepEqual(runStatus({phase:'office_read'}),['running','Читаю документ']);
  assert.equal(runStatus({phase:'mcp_my_private_server'})[1],'Обращаюсь к инструменту MCP');
  for(const outcome of ['interrupted','error','partial','cancelled',null,undefined]){
    assert.notEqual(runStatus({done:true,phase:'writing',outcome})[0],'ready');
  }
  assert.equal(runStatus({done:true,outcome:'done'})[0],'ready');
});

test('durations use the final timestamp for completed tasks and cope with client clock skew',()=>{
  assert.equal(runDuration(800,800+129*1000),'2:09');
  assert.equal(runDuration(0,3601*1000),'1:00:01');
  assert.equal(runDuration(10,9),'0:00');
  assert.equal(runDuration(10,null),'');
});

test('files use approved local download routes, no duplicated or arbitrary external URLs',()=>{
  const id='a'.repeat(32),png='b'.repeat(32);
  const doc={id,extension:'docx',name:'Договор.docx',url:'https://example.org'};
  assert.deepEqual(runFiles({files:[doc,doc,{...doc,id:'../foo'},{...doc,id:png,name:'Страница.png',extension:'png'}]}),[
    {id,name:doc.name,url:'/api/files/'+id+'/download'},
    {id:png,name:'Страница.png',url:'/api/images/'+png},
  ]);
  assert.deepEqual(runFiles({}),[]);
});

test('only completed Word reports link to their own message in the right scope',()=>{
  const row={done:true,id:'abc_-',word_report:true,answer:9,scope:'conversation'};
  assert.equal(runFiles(row)[0].url,'/api/conversations/abc_-/messages/9/word');
  assert.equal(runFiles({...row,scope:'agent',agent:'lawyer'})[0].url,'/api/sessions/lawyer/abc_-/messages/9/word');
  for(const change of [{done:false},{word_report:false},{scope:'agent',agent:'..'},{answer:0},{answer:'9/..'},{id:'../bad'}]){
    assert.deepEqual(runFiles({...row,...change}),[]);
  }
});
