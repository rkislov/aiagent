// API requests must not follow redirects. In particular a 307/308 can replay a POST with its body.
function retryDelay(header) {
  const value = header?.trim();
  if (!value) return;
  if (/^\d+$/.test(value)) {
    const ms = Number(value) * 1000;
    return Number.isSafeInteger(ms) ? ms : undefined;
  }
  if (!value.endsWith('GMT')) return;
  const time = Date.parse(value);
  if (Number.isFinite(time)) return Math.max(0, time - Date.now());
}

function failure(response, message, retryable = false) {
  const status = response?.status || 0;
  const error = Error((status ? 'HTTP ' + status + '. ' : '') + message);
  error.status = status;
  error.retryable = retryable;
  error.retryAfterMs = retryDelay(response?.headers.get('Retry-After'));
  return error;
}

export function unexpectedResponse(response) {
  return failure(response, 'Сервер вернул неожиданный ответ. Проверьте подключение и вход в аккаунт.');
}

export function safeMessage(value) {
  return typeof value === 'string' && !/<|&lt;|Unexpected token|not valid JSON/i.test(value)
    ? value.trim().slice(0, 500) : '';
}

function httpError(response, body) {
  const status = response.status;
  const detail = body?.detail;
  // Validation errors can contain a copy of the input. Display only the explanation.
  const reason = safeMessage(Array.isArray(detail) ? detail[0]?.msg : detail) ||
    safeMessage(body?.message) || safeMessage(body?.error);
  const retryMs = retryDelay(response.headers.get('Retry-After'));
  const advice = {
    401:'Сеанс истёк. Войдите в аккаунт заново.',
    403:'Доступ запрещён. Проверьте учётную запись и права доступа.',
    408:'Истекло время ожидания. Проверьте соединение.',
    413:'Слишком большой запрос. Уменьшите размер вложений или текста.',
    429:'Слишком много запросов. ' + (retryMs > 0 ? 'Подождите ' + Math.ceil(retryMs / 1000) + ' с.' : 'Подождите и попробуйте позже.'),
    502:'Шлюз не получил ответ от сервера. Подождите восстановления связи.',
    503:'Сервис временно недоступен. Попробуйте позже.',
    504:'Шлюз не дождался ответа сервера. Подождите восстановления связи.',
  }[status];
  const message = [reason, advice].filter(Boolean).join(' ') || 'Сервер не выполнил запрос. Проверьте подключение.';
  const error = failure(response, message, status === 408 || status === 429 || status >= 500);
  if (status === 409 && detail?.confirmation_required === true && detail.permissions) {
    error.permissions = detail.permissions;
  }
  return error;
}

// A rejected chat also triggers UI refreshes. Pause only the background reads;
// never queue a user action for automatic replay.
export let chatRetryAt = 0;

async function request(path, options) {
  try {
    const response = await fetch('/api' + path, {...options, redirect:'manual',
      headers:{'Content-Type':'application/json', ...options.headers}});
    if (response.status === 429 && (path === '/chat' || path === '/privacy/runs' || path.startsWith('/chat/runs/'))) {
      const delay = retryDelay(response.headers.get('Retry-After'));
      chatRetryAt = Math.max(chatRetryAt, Date.now() + Math.max(60000, delay || 0));
    }
    return response;
  } catch (error) {
    if (options.signal?.aborted || error.name === 'AbortError') throw error;
    throw failure(null, 'Нет связи с сервером. Проверьте подключение.', true);
  }
}

export function checkRedirect(response) {
  if (response.redirected || response.type === 'opaqueredirect' || (response.status >= 300 && response.status < 400)) {
    throw failure(response, 'Сервер перенаправил запрос. Проверьте адрес сервиса и войдите в аккаунт заново.');
  }
}

export async function readJson(response, validate) {
  checkRedirect(response);
  let data;
  if (response.status !== 204) {
    if (/^(text\/html|application\/xhtml\+xml)\b/i.test(response.headers.get('Content-Type'))) {
      if (!response.ok) throw httpError(response);
      throw unexpectedResponse(response);
    }
    try {
      data = await response.json();
    } catch (error) {
      if (error.name === 'AbortError') throw error;
      if (!response.ok) throw httpError(response);
      if (error instanceof TypeError) throw failure(response, 'Соединение прервано при получении ответа.', true);
      throw unexpectedResponse(response);
    }
  } else data = null;
  if (!response.ok) throw httpError(response, data);
  if (validate && !validate(data)) throw unexpectedResponse(response);
  return data;
}

const validJob = data => typeof data?.run_id === 'string' && /^[a-zA-Z0-9_-]+$/.test(data.run_id);

export async function api(path, options = {}, validate) {
  let response = await request(path, options);
  if (response.status === 428 && response.headers.get('X-Aiagent-Confirm') === 'admin'
      && ['POST','PUT','PATCH','DELETE'].includes(options.method)) {
    checkRedirect(response);
    const challenge = await response.json().catch(() => null);
    if (!/^[a-f0-9]{64}$/.test(challenge?.confirmation?.binding)) throw unexpectedResponse(response);
    const {confirmAdmin} = await import('./AdminConfirmation.jsx');
    const verify = async proof => readJson(await request('/admin/confirm', {
      method:'POST', body:JSON.stringify(proof), signal:options.signal, cache:'no-store',
    }));
    const ticket = await confirmAdmin(challenge.confirmation, verify, options.signal);
    // Exactly one replay of the unchanged, explicitly gated request.
    response = await request(path, {...options, headers:{...options.headers, 'X-Aiagent-Admin-Ticket':ticket}});
  }
  return readJson(response, path === '/privacy/runs' ? validJob : validate);
}

export async function startChat(payload, signal) {
  try {
    const response = await request('/chat', {method:'POST', body:JSON.stringify(payload), signal});
    checkRedirect(response);
    if (response.ok && response.body && /^text\/event-stream\b/i.test(response.headers.get('Content-Type'))) {
      return {stream:response};
    }
    return {job:await readJson(response, validJob)};
  } catch (error) {
    // A gateway failure may hide a successful launch. Only the user should decide whether to repeat it.
    if (!signal?.aborted && error.name !== 'AbortError' && (!error.status || error.status < 400 || error.status >= 500)) {
      error.message += ' Перед повторной отправкой проверьте «Задания» и историю диалога.';
    }
    throw error;
  }
}
