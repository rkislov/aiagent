import test from 'node:test';
import assert from 'node:assert/strict';
import {activityPhase, phaseLabel} from './chat-activity.js';
import {exchangeAccounts, exchangeAvailability, exchangeDate, exchangeHint, exchangePreview, exchangeSelection, exchangeTools} from './exchange-tools.js';

test('Exchange approval uses explicit defaults, preserves edits across polls and drops stale choices', () => {
  const accounts = exchangeAccounts({accounts:[
    {source:'exchange_server',actions:[
      {name:'exchange_server_inbox',selected:true},
      {name:'exchange_server_create_draft',selected:false},
      {name:'exchange_online_create_event',selected:true},
      {name:'exchange_server_unlisted',selected:true},
    ]},
    {source:'exchange_online',actions:[
      {name:'exchange_online_contacts',selected:true},
      {name:'exchange_online_create_event'},
    ]},
  ]});
  assert.deepEqual(exchangeSelection(accounts),['exchange_server_inbox','exchange_online_contacts']);
  const chosen = new Set(['exchange_server_create_draft','exchange_online_create_event','exchange_server_message']);
  assert.deepEqual(exchangeSelection(accounts,chosen),['exchange_server_create_draft','exchange_online_create_event']);
  assert.deepEqual(exchangeSelection(accounts.slice(0,1),chosen),['exchange_server_create_draft']);
  assert.deepEqual(exchangeSelection(accounts,new Set()),[]);
  assert.deepEqual(exchangeAccounts({accounts:[null,{}, {actions:[null]}]}),[]);
  assert.deepEqual(exchangeAccounts(),[]);
  assert.match(phaseLabel(activityPhase({type:'confirmation',skill:'exchange_access'})),/разрешения.*Exchange/);
});

test('Exchange guide hints distinguish connection scope, agent grants and chat selection', () => {
  const guide = [{name:'starter:exchange-event'}];
  const online = {id:'exchange_online', enabled:true, tools:['exchange_online_calendar']};
  const server = {id:'exchange_server', enabled:true, tools:['exchange_server_calendar','exchange_server_create_event']};
  const sources = [online,server];
  assert.equal(exchangeHint([{name:'starter:git-repository'}]), '');
  assert.match(exchangeHint(guide), /Подключите/);
  assert.match(exchangeHint(guide, {sources:[online]}), /запись/);
  assert.match(exchangeHint(guide, {sources,agentTools:['exchange_server_calendar']}), /агента/);
  assert.match(exchangeHint(guide, {sources,selected:[online.id]}), /чате/);
  assert.equal(exchangeHint(guide, {sources,agentTools:server.tools,selected:[server.id]}), '');
  assert.equal(exchangeHint(guide, {sources}), '');
});

test('Exchange skills have distinct library, activity and approval labels', () => {
  const titles = new Set();
  for (const source of ['exchange_server','exchange_online']) {
    for (const action of ['inbox','message','calendars','calendar','contacts','create_draft','create_event']) {
      const skill = source + '_' + action;
      const tool = exchangeTools[skill];
      assert.equal(tool.source, source);
      assert.equal(tool.write, action.startsWith('create_'));
      assert.match(tool.approval, /[а-я]/);
      assert.equal(phaseLabel(activityPhase({type:'skill_start',skill})), tool.phase);
      assert.equal(phaseLabel(activityPhase({type:'snapshot',phase:skill})), tool.phase);
      assert.match(tool.phase, source === 'exchange_online' ? /Microsoft 365/ : /Exchange Server/);
      titles.add(tool.title);
    }
  }
  assert.equal(titles.size, 14);
});

test('Exchange skill badges follow permissions for the correct connection', () => {
  const sources = [{id:'exchange_online',enabled:true,tools:['exchange_online_inbox']},
    {id:'exchange_server',enabled:true,tools:['exchange_server_create_draft']}];
  assert.match(exchangeAvailability('exchange_online_create_draft',sources), /Включите запись/);
  assert.equal(exchangeAvailability('exchange_server_create_draft',sources),'Запись');
  assert.equal(exchangeAvailability('exchange_online_inbox',sources),'Чтение');
  assert.equal(exchangeAvailability('exchange_online_inbox',[]),'Подключение выключено');
  assert.equal(exchangeAvailability('imap_read',sources),'');
});

test('Exchange approvals preserve the proposed time zone, message and recipients', () => {
  const input = {subject:'Договор',body:'Первая строка\nВторая строка',to:['a@example.com','b@example.com'],cc:[]};
  const result = exchangePreview(input);
  assert.equal(result.to, 'a@example.com, b@example.com');
  assert.equal(result.body, input.body);
  assert.equal(input.to.length, 2);
  assert.ok(!('cc' in result));
  assert.equal(exchangePreview({to:[]}).to,'Не указан');
  const event = exchangePreview({calendar:'',start:'2026-12-19T13:00:00+03:00',end:'2026-12-19T11:00:00Z'});
  assert.equal(event.calendar,'Основной календарь');
  assert.equal(event.start,'19.12.2026 13:00 UTC+03:00');
  assert.equal(event.end,'19.12.2026 11:00 UTC');
  assert.equal(exchangeDate('2026-12-19T11:00:01Z'),'2026-12-19T11:00:01Z');
  assert.deepEqual(exchangePreview({unread:false,offset:0}),{unread:false,offset:0});
});
