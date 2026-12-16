import test from 'node:test';
import assert from 'node:assert/strict';
import {allowedModels, modelHealth, overview, parseDollars} from './model-center.js';

test('model health prioritizes active pause, manual-only and empty history', () => {
  const now = Date.parse('2026-12-16T12:00:00Z');
  const model = {enabled:true, attempts:12, errors:1, paused_until:'2026-12-16T12:01:00Z'};
  assert.equal(modelHealth(model, now), 'paused');
  assert.equal(modelHealth(model, now + 60_000), 'warning');
  assert.equal(modelHealth({...model, enabled:false}, now + 60_000), 'manual');
  assert.equal(modelHealth({enabled:true, attempts:0}), 'idle');
  assert.equal(modelHealth({enabled:true, attempts:4, errors:0}), 'healthy');
});

test('metrics combine the same UTC day and track missing cost and token samples independently', () => {
  const day = '2026-12-16';
  const a = {day, attempts:2, total_tokens:40, usage_samples:2, cost_samples:0, cost_usd:null};
  const b = {day, attempts:3, total_tokens:50, usage_samples:2, cost_samples:2, cost_usd:0.007, errors:1};
  const stats = overview([{...a, history:[a, {day:'2026-12-15', attempts:0}]}, {...b, history:[b]}]);
  assert.equal(stats.attempts, 5);
  assert.equal(stats.errors, 1);
  assert.equal(stats.total_tokens, 90);
  assert.equal(stats.usage_samples, 4);
  assert.equal(stats.cost_samples, 2);
  assert.equal(stats.cost_usd, 0.007);
  assert.deepEqual(stats.history.map(row => row.day), ['2026-12-15', day]);
  assert.equal(stats.history[1].attempts, 5);
  assert.equal(stats.history[1].cost_samples, 2);
  assert.deepEqual(overview([]).history, []);
});

test('preview respects allowlist intersections, trust and explicit local-only routing', () => {
  const models = [
    {model:'remote', enabled:true},
    {model:'trusted', enabled:true, trusted:true},
    {model:'localhost', enabled:true, local:true, trusted:true},
    {model:'manual', enabled:false, local:true, trusted:true},
    {model:'untrusted', enabled:true, local:true},
  ];
  const preview = (...rules) => allowedModels(models, rules).map(model => model.model);
  const local = {mode:'local', models:null};
  const masked = {mode:'masked', models:null};
  assert.deepEqual(preview({mode:'normal', models:null}), models.map(row => row.model));
  assert.deepEqual(preview(masked), ['trusted', 'localhost']);
  assert.deepEqual(preview(masked, local), ['localhost']);
  assert.deepEqual(preview(local, {mode:'normal', models:['trusted']}), []);
  assert.deepEqual(preview({mode:'normal', models:[]}), []);
});

test('USD accepts comma or period, explicit zero and up to six fractional digits', () => {
  assert.equal(parseDollars('0'), 0);
  assert.equal(parseDollars('12,34'), 12.34);
  assert.equal(parseDollars('0.000001'), 0.000001);
  assert.equal(parseDollars('1000000'), 1_000_000);
  for (const invalid of ['', ' ', '-1', 'e', '1e3', '0.0000001', '1,2.3', '1000000,01']) {
    assert.equal(parseDollars(invalid), null);
  }
});
