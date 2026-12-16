import test from 'node:test';
import assert from 'node:assert/strict';
import {transcriptStream} from '../../superagent/web/static/transcript-stream.mjs';
import {appendTranscript, isAudioFile, transcribeQueue, validateAudio} from './audio.js';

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

const recordings = [{name:'a.wav'}, {name:'b.wav'}, {name:'c.wav'}];

test('previews replace one another and only final text is inserted, once per file', async () => {
  const events = [], results = [];
  const errors = await transcribeQueue(recordings, new AbortController().signal,
    row => events.push(row), row => results.push(row), async (file, signal, status, preview) => {
      status('Читаю');
      preview('Фраза');
      preview('Фраза целиком');
      status('Распознаю', 65);
      return file.name;
    });
  assert.deepEqual(errors, []);
  assert.equal(events[3].preview, 'Фраза целиком');
  assert.equal(events[4].preview, '');
  assert.equal(events[4].index, 1);
  assert.equal(events[4].total, 3);
  assert.deepEqual(results, recordings.map(({name}) => ({name, text:name, partial:false})));
});

for (const reason of [undefined, 'keep']) {
  test('stopping a queue preserves completed files and respects the partial text choice ' + (reason || 'cancel'), async () => {
    const controller = new AbortController(), results = [], started = [];
    const errors = await transcribeQueue(recordings, controller.signal,
      () => {}, row => results.push(row), async (file, signal, status, preview) => {
        started.push(file.name);
        if (file === recordings[0]) return 'Готово';
        preview('Часть');
        preview('Часть записи');
        controller.abort(reason);
        signal.throwIfAborted();
      });
    assert.deepEqual(errors, []);
    assert.deepEqual(started, ['a.wav','b.wav']);
    const expected = [{name:'a.wav', text:'Готово', partial:false}];
    if (reason) expected.push({name:'b.wav', text:'Часть записи', partial:true});
    assert.deepEqual(results, expected);
  });
}

test('failure preserves the latest draft separately and continues with the next file', async () => {
  const results = [];
  const errors = await transcribeQueue(recordings, new AbortController().signal,
    () => {}, row => results.push(row), async (file, signal, status, preview) => {
      if (file === recordings[0]) preview('До ошибки');
      if (file !== recordings[2]) throw Error('Ошибка');
      return 'Готово';
    });
  assert.equal(errors.length, 2);
  assert.deepEqual(results, [{name:'a.wav', text:'До ошибки', partial:true},
    {name:'c.wav', text:'Готово', partial:false}]);
});

test('preview waits for whole words and gives the decoder the full overlapping windows', () => {
  const previews = [], windows = [];
  let tick = 0;
  const tokenizer = {
    _decode_asr(chunks) {
      windows.push(chunks.map(({tokens})=>tokens.join('')));
      return [chunks.map(({tokens})=>tokens.join('')).join('').replace('два два', 'два')];
    }
  };
  const stream = transcriptStream(tokenizer, text=>previews.push(text), ()=>{}, ()=>tick);
  stream.put([['Один ', 'дв']]);
  stream.put([['а']]);
  stream.end();
  tick += 200;
  stream.put([[' два ', 'три']]);
  stream.end();
  assert.deepEqual(windows.at(-1), ['Один два', ' два три']);
  assert.deepEqual(previews, ['Один', 'Один два', 'Один два три']);
});
