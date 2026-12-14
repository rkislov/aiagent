function delay(milliseconds, signal) {
  signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort);
      resolve();
    }, milliseconds);
    function abort() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal?.addEventListener('abort', abort, {once: true});
  });
}

export const DEFAULT_SETTINGS = {
  localAddress: 'http://127.0.0.1:11434',
  localModel: 'llama3.1:8b',
  address: 'https://ai.kislovs.ru',
  model: 'openai:chat-latest',
  directKind: 'openai',
  directAddress: 'https://api.openai.com/v1',
  directModel: '',
  theme: 'auto',
};

const LOCAL_HOSTS = new Set(['127.0.0.1', '[::1]']);
const MAX_RESPONSE = 4_000_000;
const LOCAL_NAME = /^[a-zA-Z0-9._/-]+(?::[a-zA-Z0-9._-]+)?$/;
const REMOTE_NAME = /^[a-z][a-z0-9_-]*:.+$/;

export function endpoint(value, local = false) {
  try {
    const raw = value.trim();
    const url = new URL(raw);
    if (url.protocol === (local ? 'http:' : 'https:') && url.hostname &&
        (!local || (LOCAL_HOSTS.has(url.hostname) && /^http:\/\/(?:127\.0\.0\.1|\[::1\])(?::\d+)?\/?$/.test(raw))) &&
        !url.username && !url.password && !url.search && !url.hash && url.pathname === '/') {
      return url.origin;
    }
  } catch {
    // All invalid forms get the same actionable message.
  }
  throw new Error(local
    ? 'Укажите локальный адрес Ollama, например http://127.0.0.1:11434.'
    : 'Укажите HTTPS-адрес aiagent без дополнительного пути.');
}

export function checkedSettings(data) {
  const localModel = data.localModel.trim();
  const model = data.model.trim();
  if (!LOCAL_NAME.test(localModel) || localModel.toLowerCase().includes('cloud')) throw new Error('Укажите локальную модель Ollama.');
  if (!REMOTE_NAME.test(model) || model.length > 256) throw new Error('Укажите модель aiagent в формате провайдер:модель.');
  if (!['light', 'dark', 'auto'].includes(data.theme)) throw new Error('Выберите тему оформления.');
  const directKind = data.directKind || 'openai';
  const directAddress = directBase(data.directAddress || DEFAULT_SETTINGS.directAddress);
  const directModel = (data.directModel || '').trim();
  if (!['openai', 'anthropic', 'gemini'].includes(directKind)) throw new Error('Выберите тип API модели.');
  return {localAddress: endpoint(data.localAddress, true), localModel, address: endpoint(data.address), model,
    theme: data.theme, directKind, directAddress, directModel};
}

export function directBase(value) {
  const url = new URL(value.trim());
  if (!(url.protocol === 'https:' || url.protocol === 'http:' && LOCAL_HOSTS.has(url.hostname)) ||
      url.username || url.password || url.search || url.hash) {
    throw new Error('Для внешнего API укажите HTTPS-адрес. HTTP доступен только на этом компьютере.');
  }
  return url.href.replace(/\/+$/, '');
}

export const directAccount = settings => settings.directKind + ':' + directBase(settings.directAddress);

function providerArgs(settings, token) {
  if (!token) throw new Error('Сохраните токен внешнего API в настройках.');
  const headers = {
    openai: {Authorization: 'Bearer ' + token},
    anthropic: {'x-api-key': token, 'anthropic-version': '2023-06-01'},
    gemini: {'x-goog-api-key': token},
  }[settings.directKind];
  if (!headers) throw new Error('Выберите тип API модели.');
  return {headers, direct: true};
}

async function parseResponse(response) {
  const decoder = new TextDecoder();
  let length = 0;
  let json = '';
  for await (const chunk of response.body) {
    length += chunk.byteLength;
    if (length > MAX_RESPONSE) throw new Error('Ответ превысил допустимый размер.');
    json += decoder.decode(chunk, {stream: true});
  }
  return JSON.parse(json + decoder.decode());
}

export function clientRequest(fetcher = fetch) {
  return async function request(origin, path, {body, token, signal, local = false, direct = false, headers: extraHeaders} = {}) {
    const timeout = AbortSignal.timeout(180_000);
    const headers = {...extraHeaders};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (token) headers.Authorization = 'Bearer ' + token;
    const label = local ? 'Ollama' : direct ? 'API модели' : 'aiagent';
    let response;
    try {
      response = await fetcher((direct ? directBase(origin) : endpoint(origin, local)) + path, {
        method: body === undefined ? 'GET' : 'POST',
        redirect: 'error',
        credentials: 'omit',
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      signal?.throwIfAborted();
      throw new Error(local ? 'Ollama недоступна на этом компьютере.' : label + ' недоступен. Проверьте адрес и сеть.');
    }
    if (!response.ok) {
      await response.body?.cancel();
      throw new Error(label + ' отклонил запрос (HTTP ' + response.status + ').');
    }
    return parseResponse(response);
  };
}

export async function directModels(request, settings, token, signal) {
  const reply = await request(settings.directAddress, '/models', {...providerArgs(settings, token), signal});
  if (settings.directKind === 'gemini') return (reply.models || [])
    .filter(item => item.supportedGenerationMethods?.includes('generateContent')).map(item => item.name.replace(/^models\//, ''));
  return (reply.data || []).map(item => item.id).filter(Boolean);
}

export async function directReply(request, settings, token, messages, signal) {
  const model = settings.directModel.trim().replace(/^models\//, '');
  if (!model || model.length > 256) throw new Error('Укажите идентификатор текстовой модели в настройках API.');
  let path = '/chat/completions';
  let body = {model, messages, stream: false};
  if (settings.directKind === 'anthropic') {
    path = '/messages';
    body = {model, messages, max_tokens: 4096};
  } else if (settings.directKind === 'gemini') {
    if (!/^[\w.-]+$/.test(model)) throw new Error('Проверьте идентификатор модели Gemini.');
    path = '/models/' + model + ':generateContent';
    body = {contents: messages.map(message => ({
      role: message.role === 'assistant' ? 'model' : 'user', parts: [{text: message.content}],
    }))};
  }
  const reply = await request(settings.directAddress, path, {...providerArgs(settings, token), body, signal});
  const text = settings.directKind === 'anthropic'
    ? reply.content?.filter(item => item.type === 'text').map(item => item.text).join('')
    : settings.directKind === 'gemini'
      ? reply.candidates?.[0]?.content?.parts?.filter(item => !item.thought).map(item => item.text).join('')
      : reply.choices?.[0]?.message?.content;
  if (!text?.trim()) throw new Error('API модели завершил запрос без текста.');
  return text;
}

function isLocal(model) {
  return model?.details?.format?.toLowerCase() === 'gguf' && !model.remote_model && !model.remote_host &&
    (!model.capabilities || model.capabilities.includes('completion'));
}

export async function localModels(request, settings, signal) {
  const result = await request(settings.localAddress, '/api/tags', {local: true, signal});
  return result.models.filter(item => isLocal(item) && LOCAL_NAME.test(item.name || '') &&
    !item.name.toLowerCase().includes('cloud')).map(item => item.name).sort();
}

export async function verifyLocal(request, settings, signal) {
  const names = await localModels(request, settings, signal);
  if (!names.includes(settings.localModel)) throw new Error('Выберите установленную локальную модель Ollama.');
  const detail = await request(settings.localAddress, '/api/show', {local: true, signal, body: {model: settings.localModel}});
  if (!isLocal(detail)) throw new Error('Ollama не подтвердила, что выбранная модель локальная.');
}

export async function localReply(request, settings, messages, signal) {
  await verifyLocal(request, settings, signal);
  const reply = await request(settings.localAddress, '/api/chat', {
    local: true, signal, body: {model: settings.localModel, stream: false, messages},
  });
  if (!reply.done || !reply.message?.content?.trim()) throw new Error('Ollama завершила запрос без ответа.');
  return reply.message.content;
}

export async function remoteRun(request, {settings, token, payload, signal, progress}) {
  if (!token) throw new Error('Сохраните личный токен aiagent в настройках.');
  signal?.throwIfAborted();
  const options = {token};
  // Keep the run ID even when cancellation arrives before the POST has returned.
  const start = await request(settings.address, '/api/v1/runs', {...options, body: {...payload, model: settings.model}});
  if (!/^[a-f0-9]{32}$/.test(start.run_id || '')) throw new Error('aiagent вернул неверный номер запуска.');
  const path = '/api/v1/runs/' + start.run_id;
  let answer;
  try {
    while (true) {
      signal?.throwIfAborted();
      const batch = await request(settings.address, path, {...options, signal});
      for (const event of batch.events) {
        if (event.type === 'done') answer = event.content;
        if (event.type === 'error') throw new Error('Модель завершила работу с ошибкой. Подробности доступны в журнале aiagent.');
        if (event.type === 'cancelled') throw new DOMException('Запуск остановлен', 'AbortError');
        if (event.type === 'confirmation') progress('Ожидает подтверждения в веб-версии aiagent.');
      }
      if (batch.done) {
        if (!answer?.trim()) throw new Error('aiagent завершил запуск без текста результата.');
        return answer;
      }
      await delay(600, signal);
    }
  } catch (error) {
    if (signal?.aborted) {
      await request(settings.address, path + '/cancel', {...options, body: {}, signal: AbortSignal.timeout(8_000)}).catch(() => {});
    }
    throw error;
  }
}
