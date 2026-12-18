import {test} from 'node:test';
import assert from 'node:assert/strict';
import {historyOwner, packPrivate, unpackPrivate} from './private-history.js';

const user = {role:'user', private:true, privateQuestion:'Вопрос', text:'Вопрос\n\nисходник.docx'};
const assistant = {role:'assistant', private:true, text:'Ответ', speaker:'Модель'};

test('remember local-only processing for the next private question, without storing files in the message', async () => {
  const packed = await packPrivate([{...user,localOnly:true,files:['source']},assistant]);
  assert.deepEqual(packed[0],{role:'user',text:'Вопрос',localOnly:true});
  assert.equal(unpackPrivate(packed)[0].localOnly,true);
  assert.equal(unpackPrivate(await packPrivate([user,assistant]))[0].localOnly,false);
});

test('scope history by stable account, allow local mode only after workspace loaded', () => {
  assert.equal(historyOwner({}), null);
  assert.equal(historyOwner({current_user:{username:'x'}}), null);
  assert.equal(historyOwner({current_user:null}), 'local');
  assert.equal(historyOwner({current_user:{id:123}}), 'user-123');
  assert.notEqual(historyOwner({current_user:{id:'local'}}), 'local');
});

test('only completed private pairs, with no attachment captions, originals or routing data', async () => {
  const packed = await packPrivate([
    {...user, private:false}, {...assistant, private:false},
    user, {...assistant, error:'error'}, user, {...assistant, loading:true},
    user, {...assistant, files:['original'], unusedValues:['protected'], routing:{model:'secret'}},
    user, {role:'tool'}, assistant, user,
  ]);
  assert.deepEqual(packed, [{role:'user',text:'Вопрос'}, {role:'assistant',text:'Ответ',speaker:'Модель'}]);
});

test('reopen without server identifiers or remote sources and preserve the finished deck byte for byte', async () => {
  const bytes = Uint8Array.from({length:20003}, (_,i) => i%256);
  const original = [user,{...assistant,deck:{file:new Blob([bytes]),count:6}}];
  const packed = JSON.parse(JSON.stringify(await packPrivate(original)));
  const restored = unpackPrivate(packed.map(row => ({...row, messageId:'server-id', images:['link'], files:['url']})));
  assert.ok(restored.every(row => row.private && !row.messageId && !row.images && !row.files));
  assert.deepEqual(restored[1].unusedValues, []);
  assert.equal(restored[1].deck.count, 6);
  assert.deepEqual(new Uint8Array(await restored[1].deck.file.arrayBuffer()), bytes);
  assert.deepEqual(await packPrivate(restored), packed);
  assert.notEqual(restored[0].id, unpackPrivate(packed)[0].id);
});

test('reject invalid roles or incomplete records', () => {
  for (const bad of [[], [user], [user, {role:'tool',text:'action'}], [assistant,user],
    [user, {...assistant,deck:{count:0,data:'AA=='}}]]) assert.throws(() => unpackPrivate(bad));
});
