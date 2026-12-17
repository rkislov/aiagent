import test from 'node:test';
import assert from 'node:assert/strict';
import {speechStats, transferStats} from './audio-progress.js';
import {transcribeOnServer} from './audio-server.js';
import {transcriptStream} from '../../superagent/web/static/transcript-stream.mjs';
import {appendTranscript, isAudioFile, recordingRecognizer, releaseRecording, transcribeQueue, validateAudio} from './audio.js';

test('audio selection and drag and drop recognise extensions and audio MIME', () => {
  for (const name of ['запись.M4A', 'голос.ogg', '1.MP3', '2.opus', '3.webm', '4.wav', '5.flac', '6.aac']) {
    assert.equal(isAudioFile({name}), true);
  }
  assert.equal(isAudioFile({name:'message',type:'audio/ogg'}), true);
  for (const name of ['a.pdf','audio.mp3.txt','b.png','c.docx']) assert.equal(isAudioFile({name}), false);
});

test('validates lengths without applying the local decoding limit to server uploads', () => {
  const file = {name:'file.wav', size:200*1024*1024};
  validateAudio(file);
  validateAudio({...file,size:file.size+1});
  validateAudio({...file,size:5 * 1024**3});
  for (const size of [0, -1, 1.5, 2**53, Infinity, NaN]) {
    assert.throws(() => validateAudio({...file,size}), {code:'invalid_audio'});
  }
});

test('the transcript preserves a draft and separates recordings', () => {
  assert.equal(appendTranscript('', 'Встреча'), 'Встреча');
  assert.equal(appendTranscript('Сделай протокол', 'Встреча'), 'Сделай протокол\n\nВстреча');
});

const recordings = [{name:'a.wav'}, {name:'b.wav'}, {name:'c.wav'}];
const summary = ({name,text,partial}) => ({name,text,partial});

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
  assert.deepEqual(results.map(summary), recordings.map(({name}) => ({name, text:name, partial:false})));
  results.forEach((item,index)=>assert.equal(item.file,recordings[index]));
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
    assert.deepEqual(results.map(summary), expected);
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
  assert.deepEqual(results.map(summary), [{name:'a.wav', text:'До ошибки', partial:true},
    {name:'b.wav', text:'', partial:false}, {name:'c.wav', text:'Готово', partial:false}]);
  assert.equal(results[1].error,'Ошибка');
  assert.equal(results[1].file, recordings[1]);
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

const nextTick = () => new Promise(resolve=>setImmediate(resolve));
const api = '/api/transcription/';
const id = 'a'.repeat(43);
const chunk = 8*1024**2;
const quiet = () => {};
const signal = () => new AbortController().signal;

function browser(t, duration = 6, localText = 'Приватный текст') {
  function mock(key, replacement) {
    const original = globalThis[key];
    globalThis[key] = replacement;
    t.after(() => { if (original === undefined) delete globalThis[key]; else globalThis[key] = original; });
  }
  const audit = [], requests = [], starts = [], releases = [];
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
      for (const phase of ['model','speech','speech','preview','done']) {
        this.onmessage({data:{phase, size:100, loaded:90, elapsed:2, seconds:10, total:60, text:localText}});
      }
    }
    terminate() {}
  });
  mock('fetch', async (url, options) => {
    const body = JSON.parse(options.body);
    if (url === api+'start') {
      starts.push(body);
      return Response.json({id,chunk});
    }
    if (url === api+'release') releases.push(body);
    else audit.push([url,body]);
    return new Response(null,{status:204});
  });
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
    respond(status,body) {
      this.status = status;
      this.responseText += body;
      this.onload();
    }
    acknowledge(offset, status = 200) { this.respond(status, JSON.stringify({offset})); }
  });
  return {audit, requests, starts, releases, file: new File(['secret bytes'], 'Имя.mp3', {type:'audio/mpeg'})};
}

test('even a short recording requires a choice in ordinary chat and sends only stage names when local', async t => {
  const {audit, requests, starts, file} = browser(t);
  let choose;
  const result = recordingRecognizer(()=>false)(file,signal(),(_,__,info)=>{
    if (info?.choose) {
      assert.equal(info.localAllowed,true);
      choose = info.choose;
    }
  },quiet);
  await nextTick();
  assert.deepEqual([audit,requests,starts],[[],[],[]]);
  choose('local');
  assert.equal(await result,'Приватный текст');
  await nextTick();
  assert.deepEqual([requests,starts],[[],[]]);
  assert.deepEqual(audit,['reading','decoding','model','speech','done'].map(stage=>[api+'events',{stage}]));
});

test('a music-only preview never becomes a transcript or a successful event', async t => {
  const {audit, requests, starts, file} = browser(t, 6, '[музыка]');
  const rows = [];
  const errors = await transcribeQueue([file], signal(), info=>info.choose?.('local'), row=>rows.push(row),
    recordingRecognizer(()=>false));
  await nextTick();
  assert.equal(errors.length,1);
  assert.equal(rows[0].file,file);
  assert.equal(rows[0].quality.level,'empty');
  assert.equal(rows[0].text,'');
  assert.deepEqual(audit.at(-1), [api+'events',{stage:'error',code:'no_speech'}]);
  assert.deepEqual([starts,requests],[[],[]]);
});

test('private mode and stale choices cannot initiate a recording upload or emit diagnostics', async t => {
  const {audit, requests, starts, file} = browser(t, 600);
  for (const initial of [true,false]) {
    let privateMode = initial;
    const result = await recordingRecognizer(()=>privateMode,initial?'small':undefined)(file,signal(),
      (_, __, info)=>{
        if (!info?.choose) return;
        assert.equal(initial, false);
        privateMode = true;
        info.choose('small');
      }, quiet);
    assert.equal(result, 'Приватный текст');
  }
  await nextTick();
  assert.deepEqual([audit,requests,starts],[[],[],[]]);
});

test('cancelled audio choice never uploads, even if a stale click arrives', async t => {
  const {requests, starts, file} = browser(t, NaN);
  const controller = new AbortController();
  const result = recordingRecognizer(()=>false)(file,controller.signal,(_, __, info)=>{
    if (!info?.choose) return;
    assert.equal(info.localAllowed,true);
    controller.abort();
    info.choose('small');
  }, quiet);
  await assert.rejects(result,{name:'AbortError'});
  assert.deepEqual([requests,starts],[[],[]]);
});

test('short recording streams split NDJSON and raw bytes only after a deliberate choice', async t => {
  const {audit, requests, starts, file} = browser(t);
  file.arrayBuffer = ()=>assert.fail('Server path must not decode locally');
  const previews = [], events = [];
  const result = recordingRecognizer(()=>false)(file,signal(),(_, percent, info)=>{
    if (info?.choose) {
      assert.equal(info.localAllowed,true);
      assert.deepEqual([requests,starts],[[],[]]);
      info.choose('small');
    }
    events.push(percent);
  },text=>previews.push(text));
  await nextTick();
  assert.deepEqual(starts,[{size:file.size,model:'small'}]);
  const [upload] = requests;
  assert.equal(upload.method,'POST');
  assert.equal(upload.url,api+'chunk');
  assert.deepEqual(upload.headers,{'Content-Type':'application/octet-stream',
    'X-Recording-Id':id,'X-Recording-Offset':'0'});
  assert.equal(await upload.data.text(),'secret bytes');
  assert.equal(upload.data.name,undefined);
  upload.upload.onprogress({loaded:file.size / 2});
  assert.equal(events.at(-1),50);
  upload.acknowledge(file.size);
  await nextTick();
  const xhr = requests[1];
  assert.equal(xhr.url,api+'recognize');
  assert.deepEqual(JSON.parse(xhr.data),{id,model:'small'});
  xhr.push('{"phase":"preparing"}\n{"phase":"speech","percent":25,"text":"Во');
  assert.deepEqual(previews,[]);
  xhr.push('т"}\n{"phase":"speech","percent":50,"text":""}\n');
  xhr.push('{"phase":"speech","percent":95,"text":"готово"}\n{"phase":"done"}');
  xhr.onload();
  assert.equal(await result,'Вот\nготово');
  assert.deepEqual(previews,['Вот','Вот\nготово']);
  assert.deepEqual(audit,[]);
});

test('a file over 200 MiB is sliced sequentially and never decoded on device', async t => {
  const {file, requests, starts} = browser(t, 3800);
  // Simulate file ranges without allocating hundreds of MiB in the test runner.
  Object.defineProperty(file,'size',{value:200 * 1024**2 + 11});
  file.slice = (start,end)=>({start,end});
  file.arrayBuffer = ()=>assert.fail('must not buffer the recording');
  const uploaded = [];
  const result = recordingRecognizer(()=>false)(file,signal(),(_,__,info)=>{
    if (info?.choose) {
      assert.equal(info.localAllowed,false);
      info.choose('base');
    }
    if (info?.loaded != null) uploaded.push(info.loaded);
  },quiet);
  await nextTick();
  assert.deepEqual(starts,[{size:file.size,model:'base'}]);
  for (let start=0, i=0; start < file.size; start+=chunk, i++) {
    assert.equal(requests.length,i+1);
    const xhr = requests[i], end = Math.min(file.size,start+chunk);
    assert.equal(xhr.url,api+'chunk');
    assert.equal(xhr.headers['X-Recording-Offset'],String(start));
    assert.deepEqual(xhr.data,{start,end});
    xhr.upload.onprogress({loaded:1});
    assert.equal(uploaded.at(-1),start+1);
    xhr.acknowledge(end);
    await nextTick();
  }
  assert.equal(uploaded.at(-1),file.size);
  assert.equal(requests.at(-1).url,api+'recognize');
  requests.at(-1).respond(200,'{"phase":"speech","text":"Готово"}\n{"phase":"done"}');
  assert.equal(await result,'Готово');
});

test('a failed Base attempt can retry in Small using the existing handle, then release it once', async t => {
  const {file, requests, starts, releases} = browser(t);
  const rows = [];
  const run = model=>transcribeQueue([file],signal(),quiet,row=>rows.push(row),recordingRecognizer(()=>false,model));
  const first = run('base');
  await nextTick();
  requests[0].acknowledge(file.size);
  await nextTick();
  requests[1].respond(200,'{"phase":"error","code":"no_speech"}\n');
  assert.equal((await first).length,1);
  assert.equal(rows[0].file,file);
  assert.equal(rows[0].model,'base');
  const second = run('small');
  await nextTick();
  assert.deepEqual(starts,[{size:file.size,model:'base'}]);
  assert.deepEqual(requests.map(r=>r.url),[api+'chunk',api+'recognize',api+'recognize']);
  assert.deepEqual(requests.slice(1).map(r=>JSON.parse(r.data)),[{id,model:'base'},{id,model:'small'}]);
  requests[2].respond(200,'{"phase":"speech","text":"Встреча в среду","total":10}\n{"phase":"done"}');
  assert.deepEqual(await second,[]);
  assert.equal(rows[1].model,'small');
  assert.equal(rows[1].duration,10);
  assert.equal(rows[1].text,'Встреча в среду');
  assert.equal(rows[1].quality.level,'ok');
  releaseRecording(file);
  releaseRecording(file);
  assert.deepEqual(releases,[{id}]);
});

test('a second File with the same name and size cannot reuse an earlier recording', async t => {
  const {file, requests, starts} = browser(t);
  const other = new File(['second bytes'],file.name,{type:file.type});
  assert.equal(file.size,other.size);
  for (const candidate of [file,other]) {
    const result = transcribeOnServer(candidate,signal(),quiet,quiet);
    await nextTick();
    const upload = requests.at(-1);
    assert.equal(upload.url,api+'chunk');
    assert.equal(await upload.data.text(),await candidate.text());
    upload.acknowledge(candidate.size);
    await nextTick();
    requests.at(-1).respond(200,'{"phase":"speech","text":"Текст"}\n{"phase":"done"}');
    assert.equal(await result,'Текст');
  }
  assert.equal(starts.length,2);
});

test('a private recording above the device limit is never sent as a fallback', async t => {
  const {file, starts, requests, audit} = browser(t);
  Object.defineProperty(file,'size',{value:200 * 1024**2 + 1});
  const result = recordingRecognizer(()=>true,'small')(file,signal(),quiet,quiet);
  await assert.rejects(result,{code:'too_large'});
  await nextTick();
  assert.deepEqual([starts,requests,audit],[[],[],[]]);
});

test('expired handle requires user action, never an automatic reupload', async t => {
  const {file, requests, starts} = browser(t);
  const first = transcribeOnServer(file,signal(),quiet,quiet,'small');
  await nextTick();
  requests[0].acknowledge(file.size);
  await nextTick();
  requests[1].respond(200,'{"phase":"speech","text":"Первая версия"}\n{"phase":"done"}');
  assert.equal(await first,'Первая версия');
  const rows = [];
  const retry = transcribeQueue([file],signal(),quiet,row=>rows.push(row),recordingRecognizer(()=>false,'base'));
  await nextTick();
  requests[2].respond(410,'{"code":"expired"}');
  assert.equal((await retry).length,1);
  await nextTick();
  assert.equal(rows[0].expired,true);
  assert.equal(rows[0].file,file);
  assert.equal(starts.length,1);
  assert.equal(requests.length,3);
  assert.equal(requests[2].url,api+'recognize');
});

test('stopping an upload or stream aborts the request and optionally preserves the partial result', async t => {
  const {requests, file} = browser(t);
  const upload = new AbortController();
  const pending = transcribeOnServer(file,upload.signal,quiet,quiet);
  await nextTick();
  upload.abort();
  await assert.rejects(pending,{name:'AbortError'});
  assert.equal(requests[0].aborted,true);
  for (const reason of [undefined, 'keep']) {
    const controller = new AbortController(), saved = [];
    const result = transcribeQueue([file,file],controller.signal,quiet,row=>saved.push(row),recordingRecognizer(()=>false,'small'));
    await nextTick();
    if (reason === undefined) {
      // The cancelled upload may have reached the server despite a lost acknowledgement.
      requests.at(-1).acknowledge(file.size,409);
      await nextTick();
    }
    const xhr = requests.at(-1);
    assert.equal(xhr.url,api+'recognize');
    xhr.push('{"phase":"speech","text":"Готовая часть"}\n');
    controller.abort(reason);
    xhr.push('{"phase":"speech","text":"Лишнее"}\n');
    assert.deepEqual(await result, []);
    assert.equal(xhr.aborted,true);
    assert.deepEqual(saved.map(summary), reason ? [{name:file.name,text:'Готовая часть',partial:true}] : []);
  }
  assert.equal(requests.length,4);
});

test('HTTP errors, partial stream failures and missing completion markers surface to the user', async t => {
  const {requests, file} = browser(t);
  for (const [status, response, code] of [
    [413, '<html>too large</html>', 'too_large'], [429, '{"code":"busy"}', 'busy'],
    [200, '{"phase":"error","code":"invalid_audio"}\n', 'invalid_audio'],
    [200, '{"phase":"speech","text":"Предварительно"}\n', 'network'],
  ]) {
    const result = transcribeOnServer(file,signal(),quiet,quiet);
    await nextTick();
    if (status===200 && requests.at(-1).url===api+'chunk') {
      requests.at(-1).acknowledge(file.size);
      await nextTick();
    }
    requests.at(-1).respond(status,response);
    await assert.rejects(result,{code});
  }
});
