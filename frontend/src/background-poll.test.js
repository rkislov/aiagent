import {test} from 'node:test';
import assert from 'node:assert/strict';
import {approvals, continuations, watchRows} from './background-poll.js';
import {api, startChat} from './api-response.js';

function setup(t, respond = () => []) {
  t.mock.timers.enable({apis: ['Date', 'setTimeout']});
  t.mock.method(Math, 'random', () => 0);
  globalThis.document = new EventTarget();
  globalThis.window = new EventTarget();
  const calls = [], updates = [], polls = [];
  function api(path, {signal, cache}) {
    calls.push({path, signal, cache, when: Date.now()});
    return respond(calls.length);
  }
  function watch(config) {
    const poll = watchRows(api, config, rows => updates.push(rows));
    polls.push(poll);
    return poll;
  }
  function hide(hidden) {
    document.hidden = hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  }
  t.after(() => {
    polls.forEach(poll => poll.stop());
    delete globalThis.document;
    delete globalThis.window;
  });
  return {watch, hide, calls, updates, tick: async ms => t.mock.timers.tick(ms)};
}

test('idle lists are staggered and do not reload on window focus', async t => {
  const {watch, calls, tick} = setup(t);
  watch(continuations);
  watch(approvals);
  await tick(100);
  await tick(700);
  for (let i=0; i<10; i++) window.dispatchEvent(new Event('focus'));
  await tick(29299);
  assert.deepEqual(calls.map(c => c.path), ['/confirmations', '/chat/continuations']);
  assert.ok(calls.every(c => c.cache === 'no-store'));
  await tick(1);
  await tick(15700);
  assert.deepEqual(calls.map(c => c.when), [100, 800, 30100, 45800]);
});

test('both lists pause while hidden, abort inflight reads, resume once and clean up', async t => {
  const pending = Promise.withResolvers();
  const {watch, calls, updates, hide, tick} = setup(t, n => n <= 2 ? pending.promise : []);
  hide(true);
  const a = watch(approvals), b = watch(continuations);
  await tick(90000);
  assert.equal(calls.length, 0);
  hide(false);
  await tick(100);
  await tick(700);
  hide(true);
  assert.equal(calls.length, 2);
  assert.ok(calls.every(c => c.signal.aborted));
  pending.resolve(['stale']);
  a.refresh();
  b.refresh();
  await tick(90000);
  assert.deepEqual(updates, []);
  hide(false);
  window.dispatchEvent(new Event('online'));
  window.dispatchEvent(new Event('focus'));
  await tick(100);
  await tick(700);
  assert.deepEqual(updates, [[], []]);
  window.dispatchEvent(new Event('offline'));
  await tick(90000);
  assert.equal(calls.length, 4);
  window.dispatchEvent(new Event('online'));
  await tick(100);
  assert.equal(calls.length, 5);
  a.stop();
  b.stop();
  hide(false);
  await tick(90000);
  assert.equal(calls.length, 5);
});

test('a late GET cannot restore a decided row and a burst of refreshes queues one read', async t => {
  const pending = Promise.withResolvers();
  const {watch, calls, updates, tick} = setup(t, n => n === 1 ? pending.promise : [{id: 'new'}]);
  const poll = watch(approvals);
  await tick(100);
  for (let i=0; i<5; i++) poll.refresh();
  await tick(2000);
  assert.equal(calls.length, 1);
  pending.resolve([{id: 'stale'}]);
  await pending.promise;
  await tick(100);
  assert.deepEqual(updates, [[{id: 'new'}]]);
  assert.equal(calls.length, 2);
  await tick(10000);
  assert.equal(calls.length, 3);
});

test('a 429 holds both lists across remount, visibility and revisions until Retry-After', async t => {
  const {watch, calls, hide, tick} = setup(t, n => {
    if (n === 1) throw Object.assign(new Error(), {status: 429, retryAfterMs: 125000});
    return [];
  });
  const a = watch(approvals);
  watch(continuations);
  await tick(100);
  await tick(700);
  hide(true);
  hide(false);
  a.stop();
  const replacement = watch(approvals);
  replacement.refresh();
  await tick(124299);
  assert.equal(calls.length, 1);
  await tick(1);
  assert.equal(calls.length, 2);
  await tick(500);
  assert.equal(calls.length, 3);
  assert.notEqual(calls[1].path, calls[2].path);
});

test('network failures back off exponentially, success restores the active interval', async t => {
  const {watch, calls, tick} = setup(t, n => {
    if (n < 3) throw new TypeError('network');
    return [{done:false}];
  });
  const poll = watch(continuations);
  await tick(800);
  poll.refresh();
  await tick(14999);
  assert.equal(calls.length, 1);
  await tick(1);
  await tick(29999);
  assert.equal(calls.length, 2);
  await tick(1);
  await tick(6000);
  assert.deepEqual(calls.map(c => c.when), [800, 15800, 45800, 51800]);
});

test('throttling without Retry-After and session errors do not retry rapidly', async t => {
  const {watch, calls, tick} = setup(t, n => {
    throw Object.assign(new Error(), n === 1 ? {status: 429} : {status: 403, retryable: false});
  });
  const poll = watch(approvals);
  await tick(100);
  poll.refresh();
  await tick(59999);
  assert.equal(calls.length, 1);
  await tick(1);
  poll.refresh();
  await tick(299999);
  assert.equal(calls.length, 2);
});

test('a chat 429 holds scheduled reads and refreshes, and a run 429 can extend the pause', async t => {
  const {watch, calls, tick} = setup(t);
  const pending = watch(approvals);
  const runs = watch(continuations);
  const sent = [];
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    sent.push([path, options.method || 'GET']);
    return new Response('<!DOCTYPE html>', {status:429,
      headers:{'Content-Type':'text/html', ...(sent.length === 2 ? {'Retry-After':'90'} : {})}});
  });
  await assert.rejects(startChat({message:'hello'}), e => e.status === 429);
  pending.refresh();
  await tick(59999);
  assert.equal(calls.length, 0);
  await assert.rejects(api('/chat/runs/id?after=0&wait_ms=4000'), e => e.status === 429);
  runs.refresh();
  await tick(89999);
  assert.equal(calls.length, 0);
  await tick(1);
  await tick(800);
  assert.deepEqual(calls.map(c => c.path).sort(), ['/chat/continuations', '/confirmations']);
  assert.deepEqual(sent, [['/api/chat', 'POST'], ['/api/chat/runs/id?after=0&wait_ms=4000', 'GET']]);
});
