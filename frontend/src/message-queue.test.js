import test from 'node:test';
import assert from 'node:assert/strict';
import {nextMessage,updateQueues} from './message-queue.js';

function setup(){
  let state={};
  return (type,id,text,key='one')=>{
    state=updateQueues(state,{type,id,text,key});
    return state[key];
  };
}
test('editing suspends dispatch, save preserves FIFO, deletion is idempotent',()=>{
  const send=setup();
  send('add',1,' first ');
  send('add',2,'second');
  assert.equal(nextMessage(send('edit',1)),null);
  send('draft',null,'changed');
  assert.equal(nextMessage(send('save')).text,'changed');
  send('remove',1);
  assert.equal(nextMessage(send('remove',1)).text,'second');
  assert.equal(send('remove',2),undefined);
});
test('pause survives editing and changing conversations, resume is local',()=>{
  const send=setup();
  send('add',1,'alpha');
  send('add',2,'beta','two');
  send('pause');
  send('edit',1);
  send('draft',null,'');
  assert.equal(nextMessage(send('save')),null);
  assert.equal(nextMessage(send('edit')),null);
  assert.equal(nextMessage(send('resume')).text,'alpha');
  assert.equal(nextMessage(send('add',3,'gamma','two')),null);
  assert.equal(nextMessage(send('resume',null,null,'two')).text,'beta');
});
test('empty, overlong and unscoped messages never enter the queue',()=>{
  const send=setup();
  assert.equal(send('add',1,'   '),undefined);
  assert.equal(send('add',2,'x'.repeat(100001)),undefined);
  assert.equal(send('add',3,'text',null),undefined);
});

test('queued tasks retain the routing and privacy constraints across edits',()=>{
  const routing={priority:'speed',trusted_only:true};
  const update=(state,type,text)=>updateQueues(state,{type,key:'one',id:'a',text});
  let queues=updateQueues({},{type:'add',key:'one',id:'a',text:'Task',routing});
  queues=update(queues,'edit');
  queues=update(queues,'draft','Updated');
  queues=update(queues,'save');
  assert.deepEqual(nextMessage(queues.one),{id:'a',text:'Updated',routing});
});
