import test from 'node:test';
import assert from 'node:assert/strict';
import {guideAt, guideChoices, mentionAt, removeMention, matchAgents} from './agent-mention.js';

test('only the current @ token at a word boundary is a command',()=>{
  assert.deepEqual(mentionAt('@'),{start:0,end:1,query:''});
  const prefix='📎 @старый\nСверь ', token='@Юрист-РФ_42', caret=prefix.length+token.length;
  assert.deepEqual(mentionAt(prefix+token+' договор',caret),{start:prefix.length,end:caret,query:token.slice(1)});
  assert.equal(mentionAt('@agent',0),null);
  for (const text of ['','привет','@юрист ','@юрист задача','@law\n','@law,','a@b','юлия@дом',
    'user+test@host','https://example.org/@name','\\@literal','@@name','@a/b','/@prompt']) {
    assert.equal(mentionAt(text),null,text);
  }
});

test('ignore code and resume after matching Markdown delimiters',()=>{
  for (const text of ['`build @agent','``a ` @agent','```js\n  @agent','~~~\n@agent','````\n```\n@agent']) {
    assert.equal(mentionAt(text),null,text);
  }
  for (const text of ['`code` @dev','\\` @dev','```js\n`\n```\n@dev','~~~\n@x\n~~~~\n@dev']) {
    assert.equal(mentionAt(text)?.query,'dev',text);
  }
});

test('remove only the selected token and keep cursor, spacing and subsequent text',()=>{
  for (const [prefix,token,suffix,left,right] of [
    ['','@юрист','','',''],
    ['','@',' Проверь договор','','Проверь договор'],
    ['Проверь ','@law',' договор','Проверь ','договор'],
    ['📎 Проверь ','@юр',', пожалуйста','📎 Проверь',', пожалуйста'],
    ['@a\n  ','@b','  пункт 1\n  пункт 2','@a\n  ',' пункт 1\n  пункт 2'],
    ['Подготовь ','@dev','','Подготовь ',''],
  ]) {
    const text=prefix+token+suffix;
    const mention=mentionAt(text,prefix.length+token.length);
    assert.deepEqual(removeMention(text,mention),{text:left+right,caret:left.length});
  }
  assert.equal(removeMention('Новый черновик',mentionAt('@a')).text,'Новый черновик');
});

test('rank both titles and identifiers, preserve object identity, order and all matches',()=>{
  const agents=[
    {name:'assistant',display_name:'Старший юрист'},
    {name:'editor',display_name:'Неюрист'},
    {name:'lawyer_rf',display_name:'Юрист РФ'},
    {name:'legal',display_name:'Юрист'},
    {name:'case_notes',display_name:'Юрист — отчёты'},
    {name:'no_title'}
  ];
  assert.deepEqual(matchAgents(agents,'ЮРиСт'),[agents[3],agents[2],agents[4],agents[0],agents[1]]);
  assert.equal(matchAgents(agents,'юрист-рф')[0],agents[2]);
  assert.equal(matchAgents(agents,'ЮРИСТ_РФ')[0],agents[2]);
  assert.equal(matchAgents(agents,'LAWYER RF')[0],agents[2]);
  assert.equal(matchAgents(agents,'отчеТ')[0],agents[4]);
  assert.equal(matchAgents(agents,'title')[0],agents[5]);
  assert.deepEqual(matchAgents(agents,'xyz'),[]);
  assert.deepEqual(matchAgents(agents,''),agents);
  const many=Array.from({length:125},(_,i)=>({name:'agent_'+i}));
  assert.deepEqual(matchAgents(many,'agent'),many);
});

test('a shared agent is searchable by its published alias without changing its routing ID',()=>{
  const published={name:'shared_1234',display_name:'Бухгалтерия',alias:'report_team'};
  const [picked]=matchAgents([published],'report');
  assert.equal(picked,published);
  assert.equal(picked.name,'shared_1234');
});

test('a $ guide is separate from @, respects code and preserves prices and shell expressions',()=>{
  assert.deepEqual(guideAt('$'),{start:0,end:1,query:'',trigger:'$'});
  assert.equal(guideAt('@lawyer $ПРОТОКОЛ').query,'ПРОТОКОЛ');
  assert.equal(guideAt('Сверь $starter:risks').query,'starter:risks');
  assert.equal(guideAt('Примени $risk_check-2').query,'risk_check-2');
  assert.equal(guideAt('`$hello` $сводка').query,'сводка');
  assert.equal(guideAt('$summary @lawyer'),null);
  assert.equal(mentionAt('@lawyer $summary'),null);
  for (const text of ['$', '$s', '$su']) {
    assert.equal(guideAt('$summary',text.length),null);
  }
  for (const text of ['$100','Итого $1.50','$-3','$ 50','$٣٠','Price$plan','\\$x','$$','${env}','$(cmd)',
    'https://x/$x','/$x','$x/','в `коде $а','~~~js\n  $a','```\n$код','$тема ','$тема\n']) {
    assert.equal(guideAt(text),null,text);
  }
  assert.equal(guideAt('Сумма $300',7),null);
});

test('choosing a guide removes just that token and never an identically named agent',()=>{
  const left='@agent Проверь договор\n', token='$риски', right=' и приложение';
  const draft=left+token+right;
  const mention=guideAt(draft,left.length+token.length);
  assert.deepEqual(removeMention(draft,mention),{text:left+'и приложение',caret:left.length});
  const changed=left+'@риски'+right;
  assert.equal(removeMention(changed,mention).text,changed);
});

test('guide picker supports personal, starter and team keys, hides duplicates and caps one turn at three',()=>{
  const guides=[
    {name:'my_summary'},
    {name:'starter:summary',title:'Краткая сводка',builtin:true},
    {name:'team_17',title:'Сводка и отчёты',author:'anna'},
    {name:'followup'}
  ];
  assert.deepEqual(guideChoices(guides,'summary',[]).items,[guides[1],guides[0]]);
  assert.deepEqual(guideChoices(guides,'starter:summary',[]).items,[guides[1]]);
  assert.deepEqual(guideChoices(guides,'team_17',[]).items,[guides[2]]);
  assert.deepEqual(guideChoices(guides,'отчет',[]).items,[guides[2]]);
  assert.deepEqual(guideChoices(guides,'сводка',['team_17']).items,[guides[1]]);
  const added=guideChoices(guides,'summary',['starter:summary','my_summary']);
  assert.deepEqual(added.items,[]);
  assert.match(added.empty,/уже добавлены/);
  const capped=guideChoices(guides,'',['starter:summary','my_summary','team_17']);
  assert.deepEqual(capped.items,[]);
  assert.match(capped.empty,/три навыка/);
});
