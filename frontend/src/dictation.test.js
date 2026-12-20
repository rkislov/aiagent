import assert from 'node:assert/strict';
import test from 'node:test';
import {appendDictation, createDictation} from './dictation.js';

function fixture() {
  let microphone;
  const states = [];
  const errors = [];
  const sent = [];
  let finalized = 'Проверь договор.';
  let preview = '';
  class Recognition {
    constructor() { microphone = this; this.stops = 0; }
    start() { this.started = true; }
    stop() { this.stops++; }
    abort() { this.aborted = true; }
  }
  const dictation = createDictation(Recognition, {
    onState: state => states.push(state),
    onTranscript: (text, interim) => {
      finalized = appendDictation(finalized, text);
      preview = interim;
    },
    onError: error => errors.push(error.message),
    onSend: () => sent.push(finalized),
  });
  return {
    dictation, microphone, states, errors, sent,
    text: () => appendDictation(finalized, preview),
    emit: (...phrases) => microphone.onresult({
      results: phrases.map(([transcript, isFinal = false]) => ({isFinal, 0: {transcript}})),
    }),
  };
}

test('stopping with the microphone commits speech once for editing without sending', () => {
  const {dictation, microphone, states, emit, text, sent} = fixture();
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
  assert.equal(microphone.stops, 1);
  emit(['Сравни две версии.', true], ['Укажи отличия.', true]);
  microphone.onend();
  assert.equal(text(), 'Проверь договор. Сравни две версии. Укажи отличия.');
  assert.deepEqual(sent, []);
  assert.deepEqual(states, ['starting', 'listening', 'stopping', 'idle']);
});

test('send stops capture once and waits for the last corrected words before submitting', () => {
  const {dictation, microphone, emit, sent} = fixture();
  dictation.start();
  emit(['Сравни цены.', true], ['Укажи срок']);
  dictation.stop({send: true});
  dictation.stop({send: true});
  assert.equal(microphone.stops, 1);
  emit(['Сравни цены.', true], ['Укажи сроки поставки.', true]);
  assert.deepEqual(sent, []);
  microphone.onend();
  dictation.stop({send: true});
  assert.deepEqual(sent, ['Проверь договор. Сравни цены. Укажи сроки поставки.']);
});

test('send during microphone shutdown upgrades the pending stop and commits the last preview', () => {
  const {dictation, microphone, emit, sent} = fixture();
  dictation.start();
  emit(['Исправь ошибки']);
  dictation.stop();
  dictation.stop({send: true});
  assert.equal(microphone.stops, 1);
  assert.deepEqual(sent, []);
  microphone.onend();
  assert.deepEqual(sent, ['Проверь договор. Исправь ошибки']);
});

test('send during startup still accepts speech delivered before the end event', () => {
  const {dictation, microphone, emit, sent} = fixture();
  dictation.start();
  dictation.stop({send: true});
  assert.equal(microphone.stops, 1);
  assert.deepEqual(sent, []);
  emit(['Перечисли риски.', true]);
  microphone.onend();
  assert.deepEqual(sent, ['Проверь договор. Перечисли риски.']);
});

test('a missing end event releases the microphone and sends the visible draft only once', t => {
  t.mock.timers.enable({apis: ['setTimeout']});
  const {dictation, microphone, emit, states, sent} = fixture();
  dictation.start();
  emit(['Проверь сроки.', true], ['Сравни цены']);
  const delayedEnd = microphone.onend;
  dictation.stop({send: true});
  assert.deepEqual(sent, []);
  t.mock.timers.tick(5000);
  assert.equal(microphone.aborted, true);
  assert.equal(states.at(-1), 'idle');
  assert.deepEqual(sent, ['Проверь договор. Проверь сроки. Сравни цены']);
  delayedEnd();
  assert.equal(sent.length, 1);
});

test('recognition failure after send preserves the visible draft for review', () => {
  const {dictation, microphone, emit, errors, sent, text} = fixture();
  dictation.start();
  emit(['Проверь сроки.', true], ['Подготовь правки']);
  dictation.stop({send: true});
  microphone.onerror({error: 'network'});
  assert.equal(errors.length, 1);
  assert.deepEqual(sent, []);
  assert.equal(text(), 'Проверь договор. Проверь сроки. Подготовь правки');
  assert.equal(microphone.onend, null);
});

test('a failed stop releases capture and keeps the draft without submitting', () => {
  const {dictation, microphone, emit, errors, sent, text} = fixture();
  dictation.start();
  emit(['Проверь приложения']);
  microphone.stop = () => { throw new Error('stop failed'); };
  dictation.stop({send: true});
  assert.equal(microphone.aborted, true);
  assert.equal(errors.length, 1);
  assert.equal(text(), 'Проверь договор. Проверь приложения');
  assert.deepEqual(sent, []);
});

test('leaving the chat while waiting for the last words cancels the pending send', () => {
  const {dictation, microphone, emit, sent} = fixture();
  dictation.start();
  emit(['Сравни условия']);
  dictation.stop({send: true});
  const delayedEnd = microphone.onend;
  dictation.dispose();
  assert.equal(microphone.onend, null);
  delayedEnd();
  assert.deepEqual(sent, []);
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
