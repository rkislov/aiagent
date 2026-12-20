import test from 'node:test';
import assert from 'node:assert/strict';
import {routeEffort,routeFromEvent,routeSwitches,routeTitle} from './route-status.js';

test('route receipts follow the active model without letting tool data or an older snapshot replace it',()=>{
  const first={model:'a:one',switches:[]};
  const move={from:first.model,to:'b:two',reason:'Сбой'};
  const last={model:move.to,switches:[move]};
  assert.equal(routeFromEvent(null,{type:'session',routing:first}),first);
  for(const type of ['model_switch','snapshot','done','error']){
    assert.equal(routeFromEvent(first,{type,routing:last}),last);
  }
  assert.equal(routeFromEvent(last,{type:'snapshot',routing:first}),last);
  assert.equal(routeFromEvent(first,{type:'skill_result',routing:last}),first);
  assert.deepEqual(routeSwitches({switches:[null,{...move,raw:'sensitive'},{...move,to:''}]}),[move]);
  assert.deepEqual(routeSwitches({}),[]);
});

test('model tooltip reflects privacy and the switch preference',()=>{
  assert.match(routeTitle({}),/с заменой/);
  assert.match(routeTitle({trusted_only:true,failover:false}),/только доверенные модели · без переключения/);
});

test('show the decided level, distinguish fixed and unsupported, and preserve old receipts',()=>{
  assert.equal(routeEffort({model:'previous'}),null);
  assert.deepEqual(routeEffort({effort_mode:'auto',effort:'none'}),{label:'Выключено',mode:'Авто'});
  assert.deepEqual(routeEffort({effort_mode:'manual',effort:'enabled'}),{label:'Включено',mode:'Вручную'});
  assert.deepEqual(routeEffort({effort_mode:'fixed',effort:'medium'}),{label:'Средний',mode:'Фиксированный'});
  assert.equal(routeEffort({effort_mode:'unsupported',effort:null}).label,'Без настройки');
  assert.equal(routeEffort({effort_mode:'default',effort:null}).label,'По умолчанию');
  assert.equal(routeEffort({effort_mode:'constructor',effort:'high'}),null);
});

test('fallback displays the new level even on receipt replay',()=>{
  const first={model:'a:one',effort_mode:'auto',effort:'none'};
  const second={...first,model:'b:two',effort:'low',switches:[{from:first.model,to:'b:two',reason:'Таймаут'}]};
  const active=routeFromEvent(first,{type:'model_switch',routing:second});
  assert.equal(routeEffort(routeFromEvent(active,{type:'snapshot',routing:first})).label,'Низкий');
});
