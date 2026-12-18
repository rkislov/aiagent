import test from 'node:test';
import assert from 'node:assert/strict';
import {activityText,mailProgressText,nextActivity,phaseLabel} from './chat-activity.js';
import {runStatus} from './background-runs.js';
import {isMailReader,mailApproval,mailCoverage} from './mail-batch.js';

const progress = n => ({type:'phase',phase:'mail_batch',detail:`Разбираю почту · ${n} из 132`});
const summary = {type:'phase',phase:'mail_summary',detail:'Объединяю выводы · 132 из 132'};
const last = activity => activity.steps.at(-1);

test('a stream of mail batches refreshes the current line without adding a step per batch',()=>{
  const start={steps:['thinking','gmail_read'],wordGuideTitle:'Отчёт'};
  const search={...progress(0),detail:'Ищу письма в выбранной папке'};
  let state=nextActivity(start,search);
  assert.equal(phaseLabel(last(state)),search.detail);
  for(let n=1;n<=132;n++) {
    const event=progress(n);
    state=nextActivity(state,event);
    assert.equal(state.steps.length,3);
    assert.equal(activityText({active:true},last(state)),event.detail);
    assert.equal(nextActivity(state,event),state);
    if(n%4===0) {
      state=nextActivity(state,{...summary,detail:`Объединяю выводы · ${n} из 132`});
      assert.equal(state.steps.length,3);
      assert.equal(phaseLabel(last(state)),`Объединяю выводы · ${n} из 132`);
    }
  }
  const joined=nextActivity(state,summary);
  assert.equal(phaseLabel(last(joined)),summary.detail);
  const done=nextActivity(joined,{type:'skill_result',status:'ok'});
  assert.deepEqual(done.steps.map(phaseLabel),[
    'Думаю','Читаю Gmail',summary.detail,'Анализирую результаты',
  ]);
  const fresh=nextActivity(nextActivity(done,{type:'skill_start',skill:'imap_read'}),search);
  assert.deepEqual(fresh.steps.map(phaseLabel),[...done.steps.map(phaseLabel),'Читаю почту',search.detail]);
  assert.equal(done.wordGuideTitle,start.wordGuideTitle);
  assert.equal(start.steps.length,2);
});

test('fresh and reconnected readers restore counts, retaining a detail-less snapshot of the same step',()=>{
  const current=nextActivity({steps:['mail_batch']},{...progress(20),type:'snapshot',text:'not a counter'});
  assert.equal(current.steps.length,1);
  assert.equal(phaseLabel(last(current)),progress(20).detail);
  assert.equal(nextActivity(current,{type:'snapshot',phase:'mail_batch'}),current);
  assert.equal(activityText({active:true,reconnecting:true},last(current)),'Восстанавливаю связь');
  assert.equal(activityText({active:true,stopping:true},last(current)),'Останавливаю');
  const resumed=nextActivity(current,{...summary,type:'snapshot'});
  assert.equal(resumed.steps.length,1);
  assert.equal(phaseLabel(last(resumed)),summary.detail);
  const switched=nextActivity(resumed,{type:'phase',phase:'thinking',detail:'private text'});
  assert.equal(phaseLabel(last(switched)),'Думаю');
  assert.doesNotMatch(JSON.stringify(switched),/private text|not a counter/);
  assert.equal(phaseLabel('mail_batch'),'Разбираю почту');
  assert.equal(phaseLabel('mail_summary'),'Объединяю выводы');
});

test('active runs show aggregate counts to the owner, with a generic fallback for other accounts',()=>{
  const row={...progress(80),own:true};
  assert.equal(mailProgressText(row),row.detail);
  assert.deepEqual(runStatus(row),['running',row.detail]);
  assert.equal(mailProgressText({...row,own:false}),'Разбираю почту');
  assert.deepEqual(runStatus({phase:'mail_summary'}),['running','Объединяю выводы']);
  assert.equal(mailProgressText({phase:'thinking',detail:'other'}),'');
});

test('four IMAP readers present the requested scope and the batch size separately',()=>{
  for (const name of ['imap_read','gmail_read','mailru_mail_read','yandex_mail_read']) {
    assert.equal(isMailReader(name),true);
  }
  assert.equal(isMailReader('caldav_read'),false);
  const fields={query:'ALL',folder:'INBOX',limit:0,batch_size:20};
  const preview=mailApproval(fields);
  assert.deepEqual(preview,{...fields,query:'Все письма',limit:'Все письма за период'});
  assert.deepEqual(mailApproval({...fields,limit:preview.limit}),preview);
  assert.equal(mailApproval({...fields,limit:5}).query,'Последние письма');
  const since={...fields,query:'SINCE 01-Dec-2026',limit:100};
  assert.deepEqual(mailApproval(since),since);
});

test('coverage reports actual analysis against hits while distinguishing attempts, failures and truncation',()=>{
  const full={total:132,selected:132,scanned:132,failed:0,shortened:0,reviewed:132,partial:false};
  assert.equal(mailCoverage(full).title,'Разобрано 132 из 132');
  const subset={...full,selected:20,scanned:20,reviewed:20};
  assert.equal(mailCoverage(subset).title,'Разобрано 20 из 20');
  assert.equal(mailCoverage(subset).warning,'');
  const partial=mailCoverage({...subset,scanned:17,reviewed:15,failed:2,shortened:4,partial:true,report:'private'});
  assert.equal(partial.warning,'Неполный анализ');
  assert.equal(partial.title,'Разобрано 15 из 20');
  assert.deepEqual(Object.fromEntries(partial.counts),{
    Найдено:'132',Выбрано:'20','Попыток чтения':'17',Разобрано:'15','Ошибок чтения':'2',Сокращено:'4',
  });
  assert.doesNotMatch(JSON.stringify(partial),/private/);
  assert.equal(mailCoverage({...full,shortened:3}).warning,'Есть сокращённые письма');
  assert.equal(mailCoverage({total:0,selected:0,reviewed:0}).title,'Писем не найдено');
});
