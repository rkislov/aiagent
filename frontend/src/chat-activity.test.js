import test from 'node:test';
import assert from 'node:assert/strict';
import {currentSite,activityPhase,activityText,phaseLabel,phaseCount,nextActivity} from './chat-activity.js';

test('live and reconnected activities speak the same language without arguments',()=>{
  const stream=[{type:'phase',phase:'thinking'},{type:'skill_start',skill:'web_read',input:'hidden'},
    {type:'skill_result'},{type:'confirmation'},{type:'confirmation_result'},
    {type:'word_preflight'},{type:'delta',text:'private'},{type:'done'}];
  assert.deepEqual(stream.map(activityPhase),['thinking','web_read','analysis','waiting','analysis','office_redline','writing',null]);
  assert.equal(phaseLabel(activityPhase({type:'snapshot',phase:'web_read'})),'Читаю страницу');
  assert.equal(phaseLabel('mcp_123_secret'),'Обращаюсь к инструменту MCP');
  assert.equal(phaseLabel('2/3 · Выполняю запрос'),'2/3 · Выполняю запрос');
  assert.equal(typeof phaseLabel('constructor'),'string');
});
test('waiting, cancellation, failure and reconnection take precedence over normal activity',()=>{
  assert.equal(activityText({active:true},'waiting'),'Жду подтверждения');
  assert.equal(activityText({active:true,reconnecting:true},'waiting'),'Восстанавливаю связь');
  assert.equal(activityText({active:true,stopping:true,reconnecting:true},'writing'),'Останавливаю');
  assert.equal(activityText({outcome:'stopped'}),'Остановлено');
  assert.equal(activityText({outcome:'error'}),'Ошибка выполнения');
  assert.equal(activityText({active:false},'writing'),'Готово');
  assert.deepEqual([1,4,11,21].map(phaseCount),['1 этап','4 этапа','11 этапов','21 этап']);
});

test('the reading indicator shows a hostname without URL credentials or query values',()=>{
  assert.equal(currentSite({skill:'web_read',input:{url:'https://demo:password@www.example.org/item?secret=hidden#token'}}),'example.org');
  for(const url of ['file:///private.txt','data:text/html,test','malformed',null]){
    assert.equal(currentSite({skill:'web_read',input:{url}}),'');
  }
  assert.equal(currentSite({skill:'office_read',input:{url:'https://example.org/'}}),'');
});

test('only new Word documents announce the layout pass',()=>{
  const phase=format=>activityPhase({type:'skill_start',skill:'office_create',input:{format}});
  assert.equal(phaseLabel(phase('docx')),'Оформляю Word и проверяю вёрстку');
  assert.equal(phase('xlsx'),'office_create');
});

test('a Word guide remains visible through the turn without changing phase counts',()=>{
  const guide={word_layout:'resume',word_guide_title:'Резюме в Word'};
  const event={type:'phase',phase:'thinking',...guide};
  const start=nextActivity({steps:['thinking']},event);
  assert.equal(nextActivity(start,event),start);
  const work=nextActivity(start,{type:'skill_start',skill:'office_create'});
  const result=nextActivity(work,{type:'done',...guide});
  assert.deepEqual(result,{steps:['thinking','office_create'],wordGuideTitle:'Резюме в Word'});
  const reconnect=nextActivity({steps:['writing']},{type:'done',...guide});
  assert.equal(reconnect.wordGuideTitle,'Резюме в Word');
  assert.equal(nextActivity({steps:[]},{type:'phase',phase:'thinking',word_layout:'resume'}).wordGuideTitle,undefined);
});
