import {speechStats, transferStats} from './audio-progress.js';

const messages = {
  too_large: 'Выберите запись до 200 МиБ.',
  too_long: 'Сервер принимает записи до четырёх часов. Разделите запись на части.',
  invalid_audio: 'Не удалось прочитать запись. Попробуйте MP3 или WAV.',
  no_speech: 'Не удалось разобрать речь. Проверьте громкость записи.',
  unavailable: 'Распознавание на сервере недоступно. Попробуйте позже или выберите своё устройство.',
  busy: 'Сервер занят. Повторите попытку позже.',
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
  const fallback = {401:'session', 403:'session', 408:'timeout', 413:'too_large', 429:'busy', 503:'unavailable', 504:'timeout'};
  let code;
  try { code = JSON.parse(xhr.responseText).code; } catch { /* Proxy may return HTML. */ }
  return audioError(Object.hasOwn(messages, code) ? code : fallback[xhr.status] || 'failed');
}

// XHR offers upload progress and incremental UTF-8 response text in the same request.
export function transcribeOnServer(file, signal, progress, preview) {
  signal.throwIfAborted();
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/transcription');
  xhr.setRequestHeader('Content-Type', 'application/octet-stream');
  return new Promise((resolve, reject) => {
    const started = performance.now();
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
    const uploading = loaded => show('Отправляю запись', transferStats(loaded, file.size, (performance.now() - started) / 1000));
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
          show('Распознаю речь', {...stats, percent:item.percent ?? stats.percent});
          if (item.text?.trim()) {
            transcript += (transcript ? '\n' : '') + item.text.trim();
            preview(transcript);
          }
        }
      }
    };
    xhr.upload.onprogress = event => { if (!finished) uploading(event.loaded); };
    xhr.upload.onload = () => { if (!finished) show('Ожидаю распознавания…'); };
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
    uploading(0);
    xhr.send(file);
  });
}
