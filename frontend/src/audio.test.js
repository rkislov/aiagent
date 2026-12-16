import test from 'node:test';
import assert from 'node:assert/strict';
import {speechStats, transferStats} from './audio-progress.js';
import {transcribeOnServer} from './audio-server.js';
import {transcriptStream} from '../../superagent/web/static/transcript-stream.mjs';
import {appendTranscript, isAudioFile, needsAudioChoice, recordingRecognizer, transcribeQueue, validateAudio} from './audio.js';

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

test('the large recording chooser includes exactly 10 minutes, 20 MiB and unknown lengths', () => {
  assert.equal(needsAudioChoice(20 * 1024**2 - 1, 599.9), false);
  assert.equal(needsAudioChoice(20 * 1024**2, 1), true);
  for (const duration of [600, null, 0, NaN, Infinity]) assert.equal(needsAudioChoice(10, duration), true);
});

test('transfer rates exclude cache hits, speech estimates wait for measured progress', () => {
  assert.deepEqual(transferStats(750, 1000, 5, 500),
    {percent:75, loaded:750, size:1000, cached:500, speed:50, eta:5});
  assert.equal(transferStats(1000, 1000, 2, 1000).speed, null);
  assert.equal(transferStats(10, 100, 0).eta, null);
  assert.equal(speechStats(0, 600, 5).eta, null);
  assert.equal(speechStats(200, 0, 5).eta, undefined);
  assert.deepEqual(speechStats(150, 600, 10), {percent:25, eta:30});
  assert.equal(speechStats(90, 90, 3).eta, null);
});

function browser(t, duration = 60) {
  function mock(key, replacement) {
    const original = globalThis[key];
    globalThis[key] = replacement;
    t.after(() => { if (original === undefined) delete globalThis[key]; else globalThis[key] = original; });
  }
  const audit = [], requests = [];
  mock('Audio', class {
    duration = duration;
    set src(url) { queueMicrotask(() => this.onloadedmetadata()); }
    removeAttribute() {}
    load() {}
  });
  mock('OfflineAudioContext', class {
    async decodeAudioData() { return {duration:60, length:2, numberOfChannels:1, getChannelData:()=>[0,1]}; }
  });
  mock('Worker', class {
    postMessage() {
      for (const phase of ['model','speech','speech','done']) {
        this.onmessage({data:{phase, size:100, loaded:90, elapsed:2, seconds:10, total:60, text:'Приватный текст'}});
      }
    }
    terminate() {}
  });
  mock('fetch', async (url, options) => audit.push([url, JSON.parse(options.body)]));
  mock('XMLHttpRequest', class {
    status = 200;
    responseText = '';
    upload = {};
    headers = {};
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(key,value) { this.headers[key] = value; }
    abort() { this.aborted = true; this.onabort(); }
    send(data) { this.data = data; requests.push(this); }
    push(str) { this.responseText += str; this.onprogress(); }
  });
  return {audit, requests, file: new File(['secret bytes'], 'Имя.mp3', {type:'audio/mpeg'})};
}

test('small local audio emits only non-identifying stage names, never progress ticks', async t => {
  const {audit, requests, file} = browser(t);
  const result = await recordingRecognizer(()=>false)(file, new AbortController().signal,
    (_, __, info)=>assert.equal(info?.choose, undefined), ()=>{});
  assert.equal(result,'Приватный текст');
  assert.equal(requests.length,0);
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(audit,['reading','decoding','model','speech','done'].map(stage=>['/api/transcription/events',{stage}]));
});

test('private mode and stale choices cannot initiate a recording upload or emit diagnostics', async t => {
  const {audit, requests, file} = browser(t, 600);
  for (const initial of [true,false]) {
    let privateMode = initial;
    const result = await recordingRecognizer(()=>privateMode)(file, new AbortController().signal,
      (_, __, info)=>{
        if (!info?.choose) return;
        assert.equal(initial, false);
        privateMode = true;
        info.choose('server');
      }, ()=>{});
    assert.equal(result, 'Приватный текст');
  }
  assert.deepEqual(audit,[]);
  assert.deepEqual(requests,[]);
});

test('cancelled audio choice never uploads, even if a stale click arrives', async t => {
  const {requests, file} = browser(t, NaN);
  const controller = new AbortController();
  const result = recordingRecognizer(()=>false)(file,controller.signal,(_, __, info)=>{
    if (!info?.choose) return;
    assert.equal(info.localAllowed,true);
    controller.abort();
    info.choose('server');
  },()=>{});
  await assert.rejects(result,{name:'AbortError'});
  assert.deepEqual(requests,[]);
});

test('server route streams split NDJSON and raw bytes only after a deliberate choice', async t => {
  const {audit, requests, file} = browser(t, 3800);
  file.arrayBuffer = ()=>assert.fail('Server path must not decode locally');
  const previews = [], events = [];
  const result = recordingRecognizer(()=>false)(file,new AbortController().signal,(_, percent, info)=>{
    if (info?.choose) {
      assert.equal(info.localAllowed,false);
      assert.equal(requests.length,0);
      info.choose('server');
    }
    events.push(percent);
  },text=>previews.push(text));
  await new Promise(resolve=>setImmediate(resolve));
  const [xhr] = requests;
  assert.equal(xhr.method,'POST');
  assert.equal(xhr.url,'/api/transcription');
  assert.deepEqual(xhr.headers,{'Content-Type':'application/octet-stream'});
  assert.equal(xhr.data, file);
  xhr.upload.onprogress({loaded:file.size / 2});
  assert.equal(events.at(-1),50);
  xhr.push('{"phase":"preparing"}\n{"phase":"speech","percent":25,"text":"Во');
  assert.deepEqual(previews,[]);
  xhr.push('т"}\n{"phase":"speech","percent":50,"text":""}\n');
  xhr.push('{"phase":"speech","percent":95,"text":"готово"}\n{"phase":"done"}');
  xhr.onload();
  assert.equal(await result,'Вот\nготово');
  assert.deepEqual(previews,['Вот','Вот\nготово']);
  assert.deepEqual(audit,[]);
});

test('stopping an upload or stream aborts the request and optionally preserves the partial result', async t => {
  const {requests, file} = browser(t);
  for (const reason of [undefined, 'keep']) {
    const controller = new AbortController(), saved = [];
    const result = transcribeQueue([file,file],controller.signal,()=>{},row=>saved.push(row),transcribeOnServer);
    const xhr = requests.at(-1);
    xhr.push('{"phase":"speech","text":"Готовая часть"}\n');
    controller.abort(reason);
    xhr.push('{"phase":"speech","text":"Лишнее"}\n');
    assert.deepEqual(await result, []);
    assert.equal(xhr.aborted,true);
    assert.deepEqual(saved, reason ? [{name:file.name,text:'Готовая часть',partial:true}] : []);
  }
  assert.equal(requests.length, 2);
});

test('HTTP errors, partial stream failures and missing completion markers surface to the user', async t => {
  const {requests, file} = browser(t);
  for (const [status, response, code] of [
    [413, '<html>too large</html>', 'too_large'], [429, '{"code":"busy"}', 'busy'],
    [200, '{"phase":"error","code":"invalid_audio"}\n', 'invalid_audio'],
    [200, '{"phase":"speech","text":"Предварительно"}\n', 'network'],
  ]) {
    const result = transcribeOnServer(file,new AbortController().signal,()=>{},()=>{});
    const xhr = requests.at(-1);
    xhr.status = status;
    xhr.push(response);
    xhr.onload();
    await assert.rejects(result,{code});
  }
});
