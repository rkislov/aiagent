import assert from 'node:assert/strict';
import test from 'node:test';
import {changeProvider, keylessEndpoint, parseRule, providersForSave, routingModels} from './auto-model-settings.js';

const entry = {
  type: 'openai', base_url: 'https://company.invalid/v1', verify_tls: true, models: ['alpha', 'a:8b'],
  privacy_model: 'alpha', privacy_server: true, routing: {alpha: {enabled: false}, 'a:8b': {trusted: true, input_usd: 0, output_usd: 1}}
};

test('changing endpoint or transport never transfers permission to process confidential data', () => {
  for (const [field, value] of [['type', 'ollama'], ['base_url', 'https://other.invalid']]) {
    const next = changeProvider(entry, field, value);
    assert.deepEqual(next.routing, {});
    assert.equal(next.privacy_model, null);
  }
  const changed = changeProvider(entry, 'verify_tls', false);
  assert.equal(changed.routing['a:8b'].trusted, false);
  assert.equal(changed.routing['a:8b'].output_usd, 1);
  assert.equal(entry.routing['a:8b'].trusted, true);
});

test('manual lists and refresh retain only exact, still present model IDs', () => {
  const changed = changeProvider(entry, 'models', ['alpha', 'A:8b']);
  assert.deepEqual(changed.routing, {alpha: {enabled: false}});
  assert.deepEqual(routingModels(['a:8b', 'a:8b', 'rerank-v1', 'tts-small', 'bge-large', ' ']), ['a:8b']);
});

test('comma decimals, explicit zero and missing rates have distinct meanings', () => {
  const draft = {local: {routing: {any: {input_usd: '0,08', output_usd: '0', speed_ms: '1000'}}}};
  const saved = providersForSave(draft);
  assert.deepEqual(saved.local.routing.any, {input_usd: 0.08, output_usd: 0, speed_ms: 1000});
  assert.equal(draft.local.routing.any.input_usd, '0,08');
  assert.equal(parseRule({input_usd: ''}).value.input_usd, null);
  for (const rule of [{input_usd: 0}, {output_usd: -1}, {input_usd: 'Inf'}, {speed_ms: '1,5'}, {speed_ms: 'x'}]) {
    assert.throws(() => providersForSave({local: {routing: {model: rule}}}), /local \/ model/);
  }
});

test('custom keyless servers require opt-in per model', () => {
  assert.equal(keylessEndpoint(entry), true);
  assert.equal(keylessEndpoint({...entry, api_key_present: true}), false);
  assert.equal(keylessEndpoint({...entry, base_url: 'https://api.openai.com/v1'}), false);
  assert.equal(keylessEndpoint({...entry, type: 'ollama'}), false);
});
