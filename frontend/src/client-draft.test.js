import test from 'node:test';
import assert from 'node:assert/strict';
import {draftId, draftMessage, splitDraftMessage} from './client-draft.js';

test('chat handoff accepts only a standalone opaque fragment, including VS Code encoding', () => {
  const id = 'a4'.repeat(16);
  for (const sep of ['=', '%3d', '%3D']) assert.equal(draftId({hash:'#draft'+sep+id}), id);
  for (const hash of ['#draft=123', '#draft='+id+'&agent=other', '#draft='+id+'1', '#draft%253D'+id, '#source='+id])
    assert.equal(draftId({hash}), null);
  assert.equal(draftId({hash:'#draft='+id,search:'?cloud=google'}), null);
});

test('one visible context block round trips with code formatting and nested markers intact', () => {
  const task = 'Найди ошибку';
  const context = 'index.js\n  export function line() {}\n' + draftMessage('mail',{source:'outlook',context:'<html>'});
  const message = draftMessage(task,{source:'vscode',context});
  assert.deepEqual(splitDraftMessage(message),{source:'vscode',task,context});
  for (const draft of [null, {source:'word',context:''}, {source:'outlook',context:null}]) {
    assert.equal(draftMessage(task,draft),task);
    assert.equal(splitDraftMessage(task),null);
  }
});
