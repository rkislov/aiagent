import test from 'node:test';
import assert from 'node:assert/strict';
import {wordReviewResult} from './word-review-result.js';

test('auto-saved Word copy reports applied, invalid and unchanged edits without raw text',()=>{
  const issues=[{number:2,reason:'Фрагмент не найден в абзаце 18.'}];
  const result=wordReviewResult({status:'ok',output:{
    file:{name:'Копия.docx'},saved_edits:2,auto_approved:true,
    issues,skipped_edits:[2],unchanged_edits:[4],word_patch:[{old:'Секретные данные'}],
  }});
  assert.deepEqual(result,{
    title:'Копия сохранена автоматически',count:'Внесено 2 из 4',skipped:issues,unchanged:[4],
  });
});

test('failed review has the same summary live and in history, preferring redacted reasons',()=>{
  const issues=[{number:1,reason:'Абзац не найден.'}];
  const output={error:'В пакете нет готовых к сохранению правок.',issues,saved_edits:0,unchanged_edits:[2]};
  const live=wordReviewResult({status:'error',output,word_review:{
    edits:[{old:'Секретные данные'}],
    checks:[{status:'invalid',number:1,reason:'Исходные данные'},{status:'unchanged',number:2}],
  }});
  assert.deepEqual(live,{title:'Копия не создана',count:'Внесено 0 из 2',skipped:issues,unchanged:[2]});
  assert.deepEqual(wordReviewResult({status:'error',output}),live);
});

test('past saved copies without explicit counts and reasons stay readable',()=>{
  const result=wordReviewResult({status:'ok',output:{
    file:{name:'Копия.docx'},word_patch:[{old:'Исходный текст'}],skipped_edits:[1],
  }});
  assert.deepEqual(result,{
    title:'Копия сохранена',count:'Внесено 1 из 2',
    skipped:[{number:1,reason:'Причина не указана в истории.'}],unchanged:[],
  });
});

test('live and historical denials show a Russian explanation',()=>{
  const result=wordReviewResult({status:'error',output:{error:'Action denied: explicit confirmation was not received'}});
  assert.deepEqual(result,{title:'Копия не создана',note:'Подтверждение на сохранение не получено.'});
  assert.deepEqual(wordReviewResult({status:'denied'}),result);
});
