import test from 'node:test';
import assert from 'node:assert/strict';
import {savePrivateWord,wordReporter} from './private-word-audit.js';
import {wordEvent} from './audit-word.js';

test('saving only succeeds after close, with separate browser fallback, cancellation and write failure',async t=>{
  const events=[];
  const file=new File(['confidential'],'secret.docx');
  const log=s=>events.push(s);
  globalThis.window={isSecureContext:true};
  t.after(()=>{delete globalThis.window;delete globalThis.document;});
  let failed=false;
  window.showSaveFilePicker=async()=>({createWritable:async()=>({
    write:async blob=>{assert.equal(blob,file);},
    close:async()=>{assert.equal(events.includes('saved'),false);if(failed)throw Error('secret');},
    abort:async()=>{},
  })});
  assert.equal(await savePrivateWord(file,log),'saved');
  assert.deepEqual(events.splice(0),['saved']);
  failed=true;
  assert.equal(await savePrivateWord(file,log),'error');
  window.showSaveFilePicker=async()=>{throw new DOMException('secret','AbortError');};
  assert.equal(await savePrivateWord(file,log),'cancelled');
  delete window.showSaveFilePicker;
  globalThis.document={createElement:()=>({click(){events.push('click');}})};
  t.mock.timers.enable({apis:['setTimeout']});
  assert.equal(await savePrivateWord(file,log),'started');
  t.mock.timers.tick(30001);
  assert.deepEqual(events,['download_error','download_cancelled','click','download_started']);
});

test('word journal renders only known metadata for both scopes',async()=>{
  const messages=[];
  const {report}=wordReporter(async(_,opts)=>messages.push(JSON.parse(opts.body)),'review');
  await report('ready',104,2);
  const [word]=messages;
  const mine=wordEvent({output:word});
  assert.deepEqual(mine,wordEvent({word}));
  assert.match(mine.label,/Внесено 104 · Пропущено 2/);
  assert.doesNotMatch(JSON.stringify(wordEvent({word:{stage:'secret',ref:'secret'}})),/secret/);
  assert.notEqual(wordEvent({word:{stage:'saved'}}).label,wordEvent({word:{stage:'download_started'}}).label);
});
