import assert from 'node:assert/strict';
import test from 'node:test';
import {appendDictation, createDictation} from './dictation.js';

function fixture() {
  let microphone;
  const states = [];
  const errors = [];
  let finalized = 'Проверь договор.';
  let preview = '';
  class Recognition {
    constructor() { microphone = this; }
    start() { this.started = true; }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
  }
  const dictation = createDictation(Recognition, {
    onState: state => states.push(state),
    onTranscript: (text, interim) => {
      finalized = appendDictation(finalized, text);
      preview = interim;
    },
    onError: error => errors.push(error.message),
  });
  return {
    dictation, microphone, states, errors,
    text: () => appendDictation(finalized, preview),
    emit: (...phrases) => microphone.onresult({
      results: phrases.map(([transcript, isFinal = false]) => ({isFinal, 0: {transcript}})),
    }),
  };
}

test('updates tentative text live and adds finalized speech once', () => {
  const {dictation, microphone, states, emit, text} = fixture();
  dictation.start();
  assert.equal(microphone.started, true);
  assert.equal(microphone.continuous, true);
  assert.equal(microphone.interimResults, true);
  microphone.onaudiostart();
  emit(['Сравни две']);
  assert.equal(text(), 'Проверь договор. Сравни две');
  emit(['Сравни две версии.', true], ['Укажи']);
  assert.equal(text(), 'Проверь договор. Сравни две версии. Укажи');
  dictation.stop();
  assert.equal(microphone.stopped, true);
  emit(['Сравни две версии.', true], ['Укажи отличия.', true]);
  microphone.onend();
  assert.equal(text(), 'Проверь договор. Сравни две версии. Укажи отличия.');
  assert.deepEqual(states, ['starting', 'listening', 'stopping', 'idle']);
});

test('keeps the last visible text when recognition ends without a final result', () => {
  const {dictation, microphone, emit, text} = fixture();
  dictation.start();
  emit(['Сравни условия']);
  dictation.stop();
  microphone.onend();
  assert.equal(text(), 'Проверь договор. Сравни условия');
  assert.equal(microphone.onresult, null);
});

test('reports microphone errors and discards unconfirmed text', () => {
  const {dictation, microphone, states, errors, emit, text} = fixture();
  dictation.start();
  emit(['Сравни']);
  microphone.onerror({error: 'not-allowed'});
  assert.equal(text(), 'Проверь договор.');
  assert.deepEqual(errors, ['Разрешите сайту доступ к микрофону.']);
  assert.equal(states.at(-1), 'idle');
});

test('detaching the composer stops capture without dispatching callbacks', () => {
  const {dictation, microphone, states} = fixture();
  dictation.start();
  dictation.dispose();
  assert.equal(microphone.aborted, true);
  assert.equal(microphone.onresult, null);
  assert.equal(microphone.onend, null);
  assert.deepEqual(states, ['starting']);
});
