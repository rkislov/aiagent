import test from 'node:test';
import assert from 'node:assert/strict';
import {routeFromEvent,routeSwitches,routeTitle} from './route-status.js';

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
