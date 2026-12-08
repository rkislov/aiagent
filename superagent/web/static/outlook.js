'use strict';

const element = id => document.getElementById(id);
const tokenKey = 'aiagent-outlook-token';
const bodyLimit = 60000;

let token = '';
let currentMail = null;
let mailVersion = 0;
let analysis = null;
let hosted = false;

function status(text) {
  element('status').textContent = text;
}

function error(text = '') {
  element('error').textContent = text;
  element('error').hidden = !text;
}

function storeToken(value) {
  try {
    if (value) localStorage.setItem(tokenKey, value);
    else localStorage.removeItem(tokenKey);
  } catch {
    // Outlook can disable local storage for embedded pages.
  }
}

function storedToken() {
  try { return localStorage.getItem(tokenKey) || ''; }
  catch { return ''; }
}

async function request(path, {credential = token, draft, signal} = {}) {
  const headers = {Authorization: 'Bearer ' + credential};
  if (draft) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/v1/outlook/' + path, {
    method: draft ? 'POST' : 'GET',
    body: draft ? JSON.stringify(draft) : undefined,
    headers, signal, credentials: 'omit', cache: 'no-store',
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const failure = new Error(typeof result?.detail === 'string' ? result.detail : 'Запрос не выполнен (HTTP ' + response.status + ').');
    failure.status = response.status;
    throw failure;
  }
  return result;
}

function syncControls() {
  element('connect').hidden = Boolean(token);
  element('analysis').hidden = !token;
  element('disconnect').hidden = !token;
  element('stop').hidden = !analysis;
  element('analyze').disabled = Boolean(analysis) || !element('model').value ||
    !(hosted ? currentMail?.payload : element('pasted-mail').value.trim());
}

function clearResult() {
  analysis?.abort();
  analysis = null;
  element('answer').textContent = '';
  element('result').hidden = true;
  element('copy').textContent = 'Скопировать';
  syncControls();
}

function clipped(value, limit) {
  const text = String(value || '');
  // Avoid splitting a surrogate pair at the boundary.
  return text.slice(0, limit).replace(/[\uD800-\uDBFF]$/, '');
}

function showMail(payload) {
  element('mail-preview').hidden = false;
  element('subject').textContent = payload.subject || 'Без темы';
  element('sender').textContent = payload.sender;
  element('mail-body').textContent = payload.body || 'Текст отсутствует.';
  element('truncated').hidden = !payload.truncated;
  element('attachments-title').textContent = 'Вложения · ' + payload.attachments.length;
  element('attachment-preview').hidden = !payload.attachments.length;
  element('attachments').replaceChildren(...payload.attachments.map(({name}) => {
    const item = document.createElement('li');
    item.textContent = name;
    return item;
  }));
}

async function readMail() {
  const version = ++mailVersion;
  currentMail = null;
  clearResult();
  error();
  element('mail-preview').hidden = true;
  const item = Office.context.mailbox.item;
  if (!item || item.itemType !== Office.MailboxEnums.ItemType.Message) {
    status('Откройте письмо в Outlook.');
    return;
  }
  status('Читаю открытое письмо…');
  try {
    const body = await new Promise((resolve, reject) => {
      const callback = result => {
        if (result.status === Office.AsyncResultStatus.Succeeded) resolve(result.value);
        else reject(new Error('Outlook не смог прочитать текст письма.'));
      };
      const bodyMode = Office.MailboxEnums.BodyMode?.HostConfig;
      if (bodyMode) item.body.getAsync(Office.CoercionType.Text, {bodyMode}, callback);
      else item.body.getAsync(Office.CoercionType.Text, callback);
    });
    if (version !== mailVersion) return;
    if (item.itemId !== Office.context.mailbox.item?.itemId) {
      await readMail();
      return;
    }
    const sender = item.from || item.sender;
    const attachments = item.attachments || [];
    const payload = {
      subject: clipped(item.subject, 998),
      sender: clipped(sender?.emailAddress
        ? [sender.displayName, sender.emailAddress].filter(Boolean).join(' · ')
        : sender?.displayName, 512),
      body: clipped(body, bodyLimit),
      attachments: attachments.slice(0, 100).map(attachment => ({
        name: clipped(attachment.name, 255),
        size: Number.isSafeInteger(attachment.size) && attachment.size >= 0 ? attachment.size : 0,
      })),
      truncated: body.length > bodyLimit || attachments.length > 100,
    };
    currentMail = {itemId: item.itemId, payload};
    showMail(payload);
    status('Письмо готово к анализу.');
  } catch (failure) {
    if (version === mailVersion) {
      status('Письмо недоступно.');
      error(failure.message);
    }
  } finally {
    if (version === mailVersion) syncControls();
  }
}

async function connect(credential, remember) {
  const result = await request('models', {credential});
  const select = element('model');
  select.replaceChildren(...result.models.map(model => new Option(model, model)));
  token = credential;
  storeToken(remember ? credential : '');
  element('token').value = '';
  syncControls();
  if (!result.models.length) error('Подключите разговорную модель в настройках aiagent.');
}

element('connect').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  error();
  try {
    await connect(element('token').value.trim(), element('remember').checked);
  } catch (failure) {
    error(failure.message);
  } finally {
    button.disabled = false;
  }
});

element('disconnect').addEventListener('click', () => {
  token = '';
  storeToken('');
  clearResult();
  error();
  if (currentMail || !hosted) status('Подключите aiagent для анализа.');
});

element('refresh-message').addEventListener('click', readMail);
element('pasted-mail').addEventListener('input', () => {
  clearResult();
  status(element('pasted-mail').value.trim() ? 'Текст готов к анализу.' : 'Вставьте текст письма для анализа.');
});
element('stop').addEventListener('click', () => {
  clearResult();
  status('Ожидание остановлено.');
});

element('analysis').addEventListener('submit', async event => {
  event.preventDefault();
  if (analysis || !token) return;
  if (hosted && currentMail?.itemId !== Office.context.mailbox.item?.itemId) {
    await readMail();
    status('Открыто другое письмо. Проверьте его и запустите анализ.');
    return;
  }
  const payload = hosted ? currentMail?.payload : {body: element('pasted-mail').value.trim()};
  if (!payload?.body && !payload?.subject && !payload?.attachments?.length) {
    error('В письме нет данных для анализа.');
    return;
  }
  clearResult();
  error();
  const controller = new AbortController();
  analysis = controller;
  syncControls();
  status('Модель анализирует письмо…');
  try {
    const result = await request('analyze', {
      draft: {...payload, mode: element('mode').value, model: element('model').value},
      signal: controller.signal,
    });
    if (analysis !== controller) return;
    element('answer').textContent = result.answer;
    element('result').hidden = false;
    status('Анализ готов.');
  } catch (failure) {
    if (analysis !== controller) return;
    if (failure.status === 401) {
      token = '';
      storeToken('');
    }
    status('Анализ не завершён.');
    error(failure.message);
  } finally {
    if (analysis === controller) {
      analysis = null;
      syncControls();
    }
  }
});

element('copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(element('answer').textContent);
    element('copy').textContent = 'Скопировано';
  } catch {
    error('Выделите и скопируйте текст результата.');
  }
});

async function initialize() {
  // The same panel can be opened in an ordinary browser for manual paste.
  // An external Office SDK blocked by the browser should not block that workflow.
  const info = await Promise.race([
    window.Office?.onReady() ?? null,
    new Promise(resolve => setTimeout(resolve, 5000, null)),
  ]).catch(() => null);
  hosted = Boolean(info?.host && info.host === window.Office?.HostType.Outlook);
  if (hosted) {
    const mailbox = Office.context.mailbox;
    if (mailbox.addHandlerAsync && Office.EventType.ItemChanged) {
      mailbox.addHandlerAsync(Office.EventType.ItemChanged, readMail);
    }
    await readMail();
  } else {
    element('manual-mail').hidden = false;
    element('send-hint').textContent = 'По кнопке «Анализировать» вставленный текст передаётся выбранной модели.';
    status('Вставьте текст письма для анализа.');
  }
  const credential = storedToken();
  if (credential) {
    element('remember').checked = true;
    try {
      await connect(credential, true);
    } catch (failure) {
      if (failure.status === 401 || failure.status === 403) storeToken('');
      error(failure.message);
    }
  }
  syncControls();
}

initialize();
