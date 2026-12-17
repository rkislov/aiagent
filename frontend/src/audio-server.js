import {speechStats, transferStats} from './audio-progress.js';

const messages = {
  too_large: 'Сервер отклонил часть записи. Проверьте лимит загрузки прокси.',
  too_long: 'Сервер принимает записи до четырёх часов. Разделите запись на части.',
  invalid_audio: 'Не удалось прочитать запись. Попробуйте MP3 или WAV.',
  no_speech: 'Не удалось разобрать речь. Проверьте громкость записи или смените модель.',
  unavailable: 'Эта модель недоступна на сервере. Выберите другую модель или своё устройство.',
  busy: 'Сервер занят. Повторите попытку позже.',
  expired: 'Время хранения записи истекло. Для повтора отправьте её ещё раз.',
  incomplete: 'Передача записи прервалась. Повторите загрузку.',
  capacity: 'Нет места для новой записи. Уберите ненужные записи или повторите попытку позже.',
  cancelled: 'Распознавание на сервере остановлено.',
  timeout: 'Время ожидания истекло. Попробуйте более короткую запись.',
  network: 'Соединение с сервером прервалось. Проверьте подключение и повторите попытку.',
  session: 'Войдите в aiagent заново и повторите попытку.',
  failed: 'Сервер не смог завершить распознавание.',
};

export function audioError(code, message) {
  return Object.assign(new Error(message || (Object.hasOwn(messages, code) ? messages[code] : messages.failed)), {code});
}

function httpError(xhr) {
  const fallback = {401:'session', 403:'session', 408:'timeout', 410:'expired', 413:'too_large', 429:'busy',
    503:'unavailable', 504:'timeout', 507:'capacity'};
  let code;
  try { code = JSON.parse(xhr.responseText).code; } catch { /* Proxy may return HTML. */ }
  return audioError(Object.hasOwn(messages, code) ? code : fallback[xhr.status] || 'failed');
}

// Keys are File object identities. Same names or sizes never imply the same recording.
const uploads = new WeakMap();
const api = '/api/transcription/';
function release(id) {
  void fetch(api + 'release', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id}), keepalive:true, redirect:'error'}).catch(()=>{});
}
export function releaseRecording(file) {
  const handle = uploads.get(file);
  uploads.delete(file);
  if (handle) release(handle.id);
}

async function start(file, model, signal) {
  let response;
  try {
    response = await fetch(api + 'start', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({size:file.size, model}), signal, redirect:'error'});
  } catch {
    signal.throwIfAborted();
    throw audioError('network');
  }
  if (!response.ok) throw httpError({status:response.status, responseText:await response.text()});
  const data = await response.json().catch(()=>null);
  if (!/^[\w-]{43}$/.test(data?.id) || !Number.isSafeInteger(data.chunk) || data.chunk < 1 || data.chunk > 8*1024**2) {
    throw audioError('failed');
  }
  if (signal.aborted) {
    release(data.id);
    signal.throwIfAborted();
  }
  const handle = {id:data.id, chunk:data.chunk, offset:0};
  uploads.set(file, handle);
  return handle;
}

function sendChunk(file, handle, signal, progress) {
  const xhr = new XMLHttpRequest();
  const end = Math.min(file.size,handle.offset+handle.chunk);
  xhr.open('POST', api + 'chunk');
  xhr.setRequestHeader('Content-Type','application/octet-stream');
  xhr.setRequestHeader('X-Recording-Id',handle.id);
  xhr.setRequestHeader('X-Recording-Offset',String(handle.offset));
  xhr.timeout = 15*60*1000;
  const abort = () => xhr.abort();
  return new Promise((resolve,reject) => {
    signal.addEventListener('abort',abort,{once:true});
    xhr.upload.onprogress = event => progress(handle.offset + event.loaded);
    xhr.onabort = ()=>reject(signal.reason || audioError('cancelled'));
    xhr.onerror = ()=>reject(audioError('network'));
    xhr.ontimeout = ()=>reject(audioError('timeout'));
    xhr.onload = () => {
      // A lost acknowledgement can leave the server exactly one chunk ahead.
      if (![200,409].includes(xhr.status)) return reject(httpError(xhr));
      let offset;
      try { offset = JSON.parse(xhr.responseText).offset; } catch { return reject(audioError('network')); }
      if (offset !== end) return reject(audioError('incomplete'));
      handle.offset = offset;
      progress(offset);
      resolve();
    };
    xhr.send(file.slice(handle.offset,end));
  }).finally(()=>signal.removeEventListener('abort',abort));
}

export async function transcribeOnServer(file, signal, progress, preview, model = 'small', isPrivate = ()=>false) {
  const guard = () => {
    signal.throwIfAborted();
    if (isPrivate()) throw audioError('cancelled');
  };
  guard();
  let handle = uploads.get(file);
  try {
    if (!handle) handle = await start(file,model,signal);
    const started = performance.now(), initial = handle.offset;
    const uploading = loaded => {
      const stats = transferStats(loaded,file.size,(performance.now()-started)/1000,initial);
      progress('Отправляю запись',stats.percent,{...stats,server:true});
    };
    if (handle.offset < file.size) uploading(handle.offset);
    while (handle.offset < file.size) {
      guard();
      await sendChunk(file,handle,signal,uploading);
    }
    guard();
    return await recognize(handle.id,model,signal,progress,preview);
  } catch (error) {
    // An expired handle requires a new explicit upload, never a silent replay.
    if (error?.code === 'expired') uploads.delete(file);
    throw error;
  }
}

function recognize(id, model, signal, progress, preview) {
  const xhr = new XMLHttpRequest();
  xhr.open('POST',api + 'recognize');
  xhr.setRequestHeader('Content-Type','application/json');
  return new Promise((resolve, reject) => {
    let offset = 0, speechStarted, transcript = '', finished = false;
    const stop = () => { finish(signal.reason); xhr.abort(); };
    function finish(error) {
      if (finished) return;
      finished = true;
      signal.removeEventListener('abort', stop);
      if (error) reject(error);
      else if (!transcript) reject(audioError('no_speech'));
      else resolve(transcript);
    }
    const show = (label, stats = {}) => progress(label, stats.percent, {...stats, server:true});
    const consume = final => {
      if (finished || xhr.status !== 200) return;
      const data = xhr.responseText;
      while (!finished && offset < data.length) {
        let end = data.indexOf('\n', offset);
        if (end < 0 && !final) break;
        if (end < 0) end = data.length;
        const line = data.slice(offset, end).trim();
        offset = end + 1;
        if (!line) continue;
        let item;
        try {
          item = JSON.parse(line);
          if (!['preparing','speech','done','error'].includes(item?.phase) ||
              (item.text != null && typeof item.text !== 'string')) throw Error();
        }
        catch { finish(audioError('failed')); xhr.abort(); return; }
        if (item.phase === 'error') finish(audioError(item.code));
        if (item.phase === 'done') finish();
        if (item.phase === 'preparing') show('Подготавливаю запись…');
        if (item.phase === 'speech') {
          const now = performance.now();
          speechStarted ??= now;
          const stats = speechStats(item.seconds, item.total, (now - speechStarted) / 1000);
          show('Распознаю речь', {...stats, percent:item.percent ?? stats.percent, totalSeconds:item.total});
          if (item.text?.trim()) {
            transcript += (transcript ? '\n' : '') + item.text.trim();
            preview(transcript);
          }
        }
      }
    };
    xhr.onprogress = () => consume(false);
    xhr.onload = () => {
      if (finished) return;
      if (xhr.status !== 200) return finish(httpError(xhr));
      consume(true);
      if (!finished) finish(audioError('network'));
    };
    xhr.onerror = () => finish(audioError('network'));
    xhr.ontimeout = () => finish(audioError('timeout'));
    xhr.onabort = () => finish(audioError('cancelled'));
    signal.addEventListener('abort', stop, {once:true});
    show('Ожидаю распознавания…');
    xhr.send(JSON.stringify({id,model}));
  });
}
