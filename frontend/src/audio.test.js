import test from 'node:test';
import assert from 'node:assert/strict';
import {appendTranscript, isAudioFile, validateAudio} from './audio.js';

test('audio selection and drag and drop recognise extensions and audio MIME', () => {
  for (const name of ['запись.M4A', 'голос.ogg', '1.MP3', '2.opus', '3.webm', '4.wav', '5.flac', '6.aac']) {
    assert.equal(isAudioFile({name}), true);
  }
  assert.equal(isAudioFile({name:'message',type:'audio/ogg'}), true);
  for (const name of ['a.pdf','audio.mp3.txt','b.png','c.docx']) assert.equal(isAudioFile({name}), false);
});

test('rejects empty or oversized audio before reading or loading the model', () => {
  const file = {name:'file.wav', size:200*1024*1024};
  validateAudio(file);
  assert.throws(() => validateAudio({...file,size:0}), /непустой/);
  assert.throws(() => validateAudio({...file,size:file.size+1}), /200/);
});

test('the transcript preserves a draft and separates recordings', () => {
  assert.equal(appendTranscript('', 'Встреча'), 'Встреча');
  assert.equal(appendTranscript('Сделай протокол', 'Встреча'), 'Сделай протокол\n\nВстреча');
});
