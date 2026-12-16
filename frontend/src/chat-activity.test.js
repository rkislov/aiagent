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

test('model switches show one sanitized activity per move including a missed switch on reconnect',()=>{
  const move={from:'local:first',to:'local:second',reason:'Истекло время ожидания'};
  const second={from:move.to,to:'local:third',reason:'Сервис временно недоступен'};
  const event={type:'model_switch',routing:{model:move.to,switches:[{...move,data:'hidden'}]}};
  const activity=nextActivity({steps:['thinking']},event);
  assert.deepEqual(activity.steps,['thinking',{kind:'model_switch',...move}]);
  assert.equal(phaseLabel(activity.steps.at(-1)),move.from+' → '+move.to+' · '+move.reason);
  assert.match(activityText({active:true},activity.steps.at(-1)),/local:second/);
  assert.equal(activityText({active:true,stopping:true},activity.steps.at(-1)),'Останавливаю');
  assert.equal(nextActivity(activity,event),activity);
  const routing={model:second.to,switches:[move,second]};
  const reconnected=nextActivity(activity,{type:'snapshot',phase:'writing',routing});
  assert.deepEqual(reconnected.steps,[...activity.steps,{kind:'model_switch',...second},'writing']);
  assert.equal(nextActivity(reconnected,{type:'done',routing}),reconnected);
  assert.equal(nextActivity(reconnected,{type:'error',routing}),reconnected);
  const failure=nextActivity({steps:['thinking']},{type:'error',routing,error:'hidden'});
  assert.equal(failure.steps.length,3);
  assert.doesNotMatch(JSON.stringify(failure),/hidden/);
  const prefilled=nextActivity({steps:['model_switch']},{type:'snapshot',phase:'model_switch',routing});
  assert.deepEqual(prefilled.steps,reconnected.steps.slice(1,3));
});
