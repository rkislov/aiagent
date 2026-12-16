import {api, checkRedirect, readJson, safeMessage, unexpectedResponse} from './api-response.js';

const isEvent = event => typeof event?.type === 'string' && !!event.type;
const cleanEvent = event => event.type === 'error'
  ? {...event, error:safeMessage(event.error) || 'Сервис вернул ошибку. Проверьте статус задания.'}
  : event;

export async function readEvents(response, update) {
  checkRedirect(response);
  if (!response.ok) await readJson(response);
  if (!response.body || !/^text\/event-stream\b/i.test(response.headers.get('content-type'))) {
    throw unexpectedResponse(response);
  }
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '', finished = false;
  function frames(final = false) {
    if (final && buffer.trim()) buffer += '\n\n';
    let match;
    while ((match = /\r?\n\r?\n/.exec(buffer))) {
      const frame = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      const data = frame.split(/\r?\n/).filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).replace(/^ /, '')).join('\n');
      if (!data) continue;
      let event;
      try {event = JSON.parse(data);}
      catch {throw unexpectedResponse(response);}
      if (!isEvent(event)) throw unexpectedResponse(response);
      if (['done','error','cancelled'].includes(event.type)) finished = true;
      update(cleanEvent(event));
    }
  }
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) {buffer += decoder.decode(); frames(true); break;}
      buffer += decoder.decode(value, {stream:true});
      frames();
    }
  } finally {reader.releaseLock();}
  if (!finished) throw Error('Поток ответа прерван. Перед повторной отправкой проверьте историю диалога.');
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {signal.removeEventListener('abort', abort); resolve();}, ms);
    function abort() {
      clearTimeout(timer);
      signal.removeEventListener('abort', abort);
      reject(new DOMException('Stopped','AbortError'));
    }
    signal.addEventListener('abort', abort, {once:true});
    if (signal.aborted) abort();
  });
}

function validBatch(data, after) {
  return typeof data?.done === 'boolean' && Array.isArray(data.events) && data.events.every(isEvent)
    && (after === null || (Number.isSafeInteger(data.cursor) && data.cursor >= Math.max(0, after)));
}

// Count time spent waiting on the server toward the interval. Older servers may answer immediately.
export function pollDelay(elapsed, idle, hidden) {
  const interval = hidden ? 3500 : idle === 0 ? 700 : Math.min(1500, 750 + idle * 250);
  return Math.max(0, interval - elapsed);
}

// Only reads with a cursor are replayable. Private runs consume events on each GET.
export async function readPollingEvents(runId, update, signal, {after = null, onReconnect = () => {}} = {}) {
  let terminal = false, failures = 0, idle = 0, gap = false;
  while (!signal.aborted) {
    const started = performance.now();
    let data;
    try {
      const path = '/chat/runs/' + encodeURIComponent(runId) + (after === null ? '' : '?after=' + after + '&wait_ms=4000');
      data = await api(path, {signal, cache:'no-store'}, body => validBatch(body, after));
    } catch (error) {
      if (signal.aborted || error.name === 'AbortError' || after === null) throw error;
      if (!error.retryable || ++failures > 9 || error.retryAfterMs > 60000) {
        error.message += ' Проверьте результат в «Заданиях» или истории диалога.';
        throw error;
      }
      onReconnect(true);
      const base = error.status === 429 ? 3000 : 1000;
      await wait(Math.max(error.retryAfterMs || 0, Math.min(15000, base * 2 ** (failures - 1))), signal);
      continue;
    }
    if (failures) {failures = 0; onReconnect(false);}
    if (after !== null) after = data.cursor;
    if (data.gap) gap = true;
    for (const event of data.events) {
      if (['done','error','cancelled'].includes(event.type)) terminal = true;
      update(cleanEvent(event));
    }
    if (data.done) {
      if (!terminal) throw Error('Запуск завершился без ответа. Проверьте историю диалога.');
      return gap;
    }
    idle = data.events.length ? 0 : idle + 1;
    const delay = pollDelay(performance.now() - started, idle, globalThis.document?.hidden);
    if (delay) await wait(delay, signal);
  }
  throw new DOMException('Stopped','AbortError');
}
