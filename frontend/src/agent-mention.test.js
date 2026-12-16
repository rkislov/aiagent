import test from 'node:test';
import assert from 'node:assert/strict';
import {mentionAt, removeMention, matchAgents} from './agent-mention.js';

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
