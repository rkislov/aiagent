import test from 'node:test';
import assert from 'node:assert/strict';
import {transcriptionEvent, transcriptionFilters} from './audit-transcription.js';

test('transcription filters preserve scope and status without sending UI fields', () => {
  const filters = {agent:'lawyer', skill:'office_read', account:'alice', status:'error', date:'2026-12-16'};
  assert.deepEqual(transcriptionFilters({...filters, audio:''}), filters);
  for (const audio of ['all', 'audio_local', 'audio_server']) {
    assert.deepEqual(transcriptionFilters({...filters, audio}),
      {...filters, agent:'transcription', skill:audio === 'all' ? '' : audio});
  }
});

test('account and admin transcription journals show the same stage, location and reason', () => {
  const row = {skill:'audio_server', status:'error'};
  const mine = transcriptionEvent({...row, output:{stage:'error', code:'no_speech'}});
  assert.deepEqual(mine, {label:'На сервере · Ошибка распознавания', error:'В записи не удалось распознать речь.'});
  assert.deepEqual(transcriptionEvent({...row, transcription_stage:'error', transcription_code:'no_speech'}), mine);
  const local = {skill:'audio_local', status:'ok'};
  assert.equal(transcriptionEvent({...local, output:{stage:'model'}}).label, 'На устройстве · Загрузка модели');
  assert.equal(transcriptionEvent({...local, stage:'speech'}).label, 'На устройстве · Распознавание речи');
});

test('unexpected transcription data never appears in event descriptions', () => {
  for (const code of ['meeting.webm', '__proto__', 'constructor']) {
    const output = {stage:'private.wav', code, name:'private.wav', text:'Private meeting', error:'private.wav'};
    assert.deepEqual(transcriptionEvent({skill:'audio_local', status:'error', output}), {
      label:'На устройстве · Транскрибация', error:'Не удалось расшифровать запись.',
    });
  }
});
