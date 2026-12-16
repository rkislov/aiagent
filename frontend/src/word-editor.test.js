import test from 'node:test';
import assert from 'node:assert/strict';
import {draftReducer, initialDraft, paragraphLimit, previewText, replacement, rewritePrompt, insertSuggestion, selectionAt} from './word-editor.js';

const path='paragraph/1';
const source='📄 10 и 10 дней';
const part=(start,text)=>({path,source,start,text});
const apply=(draft,edit)=>draftReducer(draft,{type:'edit',edit});

test('selection counts Unicode code points and keeps the selected duplicate',()=>{
  const prefix={selectNodeContents(){},setEnd(){},toString(){return '📄 10 и ';}};
  const start=selectionAt({}, {cloneRange:()=>prefix,startOffset:8});
  assert.equal(start,7);
  const edit=replacement(null,part(start,'10'),'12');
  assert.deepEqual(edit,{path,start:7,old:'10',new:'12'});
  assert.equal(previewText(source,edit),'📄 10 и 12 дней');
  assert.throws(()=>replacement(null,part(8,'10'),'12'),/Выделение/);
});

test('overlapping, disjoint and whole-paragraph changes use the same immutable source',()=>{
  let edit=replacement(null,part(7,'10'),'двадцать');
  edit=replacement(edit,part(15,' дней'),' дней просрочки');
  assert.equal(previewText(source,edit),'📄 10 и двадцать дней просрочки');
  edit=replacement(edit,part(2,'10 и двадцать дней'),'21 день');
  assert.equal(previewText(source,edit),'📄 21 день просрочки');
  edit=replacement(edit,part(0,'📄 21 день просрочки'),'Итог');
  assert.deepEqual(edit,{path,start:0,old:source,new:'Итог'});
});

test('deleting a paragraph and restoring it leaves no dirty edits',()=>{
  const removal=replacement(null,part(0,source),'');
  assert.equal(previewText(source,removal),'');
  const draft=apply(initialDraft,removal);
  const restored=apply(draft,replacement(removal,part(0,''),source));
  assert.equal(restored.edits.size,0);
  assert.equal(draft.edits.get(path).new,'');
});

test('undo, redo, branching and reset never mutate the original batch',()=>{
  const first=replacement(null,part(2,'10'),'15');
  const second={...first,path:'table/1/1/1/paragraph/2'};
  const draft=apply(apply(initialDraft,first),second);
  const prior=draftReducer(draft,{type:'undo'});
  assert.deepEqual([...prior.edits.values()],[first]);
  assert.deepEqual([...draftReducer(prior,{type:'redo'}).edits.values()],[first,second]);
  const branch=apply(prior,{...first,new:'19'});
  assert.equal(draftReducer(branch,{type:'redo'}).edits.size,1);
  assert.equal(draftReducer(branch,{type:'undo'}).edits.get(path).new,'15');
  assert.equal(draft.edits.size,2);
  assert.equal(draftReducer(branch,{type:'reset'}).edits.size,0);
  assert.equal(initialDraft.edits.size,0);
});

test('rejects stale targets, read-only paragraphs and excessively long changes',()=>{
  assert.throws(()=>replacement(null,{...part(2,'10'),path:''},'Х'));
  assert.throws(()=>replacement(null,part(2,'10'),'Х'.repeat(paragraphLimit)),/абзац/);
  const edited=replacement(null,part(2,'10'),'20');
  assert.throws(()=>replacement(edited,part(2,'10'),'30'),/Выделение/);
});

test('rewrite requests delimit the precise selection and ask only for replacement text',()=>{
  const text='📄\n"текст"';
  const prompt=rewritePrompt(text,'  Сократи ');
  assert.ok(prompt.includes(JSON.stringify(text)));
  assert.ok(prompt.endsWith('Сократи'));
  assert.ok(!prompt.includes(source));
});

test('AI rewrites retain indentation and surrounding spaces independently of the model',()=>{
  assert.equal(insertSuggestion('\tНачало абзаца.','  Другой текст.\n'),'\tДругой текст.');
  assert.equal(insertSuggestion(' 10 дней ','15 дней'),' 15 дней ');
  assert.ok(!rewritePrompt('\tАбзац','Уточни').includes('\\t'));
});
