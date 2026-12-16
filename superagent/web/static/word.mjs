import {applyWordEdits, readWordSnapshot} from './word-review.mjs?v=5';
import {fitPromptHeight, watchPromptWidth} from './prompt-height.mjs?v=1';
import {agentOption, draftLink} from './office-draft.mjs?v=1';
import {wordApprovalLabel, wordReviewGroups} from './word-preflight.mjs?v=1';

const element = id => document.getElementById(id);
const chat = draftLink(element('draft-link'));
const filesPath = '/api/v1/word/files';
const wordRunsPath = '/api/v1/word/runs';
const sessionKey = 'aiagent-word-device';
const maxDocumentBytes = 100 * 1024 * 1024;
const scopeHints = {
  selection: 'В aiagent уйдёт только выделенный текст. Правки вернутся отдельным DOCX с этим фрагментом.',
  full: 'В aiagent уйдёт копия открытого документа. Правки вернутся отдельным DOCX.',
};

let token = '';
let operation = null;
let approval = null;
let resultFile = null;
let applicable = null;
let canApply = false;

function status(text) {
  element('status').textContent = text;
}

function showError(message = '') {
  element('error').textContent = message;
  element('error').hidden = !message;
}

function rememberedSession() {
  try { return localStorage.getItem(sessionKey) || ''; }
  catch { return ''; }
}

function forgetSession(credential) {
  try {
    if (rememberedSession() === credential) localStorage.removeItem(sessionKey);
  } catch { /* Word may block local storage */ }
}

async function request(path, {body, binaryName, signal, blob = false, credential = token} = {}) {
  const headers = {Authorization: 'Bearer ' + credential};
  if (binaryName) {
    headers['Content-Type'] = 'application/octet-stream';
    headers['X-Office-Filename'] = encodeURIComponent(binaryName);
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const response = await fetch(path, {
    headers, signal, credentials: 'omit', cache: 'no-store',
    method: body === undefined ? 'GET' : 'POST',
    body: binaryName || body === undefined ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const error = new Error(typeof data?.detail === 'string' ? data.detail
      : response.status === 413 ? 'Файл превышает лимит загрузки.'
      : `Запрос к aiagent не выполнен (HTTP ${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return blob ? response.blob() : response.json();
}

function officeValue(call) {
  return new Promise((resolve, reject) => {
    call(result => {
      if (result.status === Office.AsyncResultStatus.Succeeded) resolve(result.value);
      else reject(new Error(result.error?.message || 'Word не смог прочитать документ.'));
    });
  });
}

function documentName(url) {
  const name = (url || '').split(/[?#]/)[0].split(/[\\/]/).pop();
  let decoded = name || '';
  try { decoded = decodeURIComponent(decoded); } catch { /* use the original name */ }
  const stem = decoded.replace(/\.[^.]*$/, '').replace(/[\\/\r\n\x00]/g, '').trim();
  return (Array.from(stem).slice(0, 170).join('') || 'Документ Word') + '.docx';
}

async function sendDocument(scope, signal, snapshot) {
  const hostDocument = Office.context.document;
  if (scope === 'selection') {
    status('Читаю выделение…');
    const text = snapshot?.text ?? await officeValue(done => hostDocument.getSelectedDataAsync(Office.CoercionType.Text, done));
    if (!text.trim()) throw new Error('В Word выделите текст для рецензирования.');
    if (text.length > 50_000) throw new Error('Выделено больше 50 000 символов. Сократите выделение или отправьте весь документ.');
    signal.throwIfAborted();
    return request(filesPath + '/selection', {body: {text}, signal});
  }
  status('Получаю копию документа из Word…');
  const properties = await officeValue(done => hostDocument.getFilePropertiesAsync(done)).catch(() => ({}));
  signal.throwIfAborted();
  const document = await officeValue(done => hostDocument.getFileAsync(Office.FileType.Compressed, {sliceSize: 64 * 1024}, done));
  try {
    if (!document.size || document.size > maxDocumentBytes) throw new Error('Нужен непустой DOCX до 100 МиБ.');
    const parts = [];
    for (let index = 0; index < document.sliceCount; index += 1) {
      signal.throwIfAborted();
      const slice = await officeValue(done => document.getSliceAsync(index, done));
      signal.throwIfAborted();
      parts.push(new Uint8Array(slice.data));
      status(`Читаю документ · ${index + 1} из ${document.sliceCount}`);
    }
    signal.throwIfAborted();
    status('Отправляю копию документа в aiagent…');
    return await request(filesPath, {body: new Blob(parts), binaryName: documentName(properties.url), signal});
  } finally {
    await officeValue(done => document.closeAsync(done)).catch(() => {});
  }
}

function setBusy(busy) {
  const available = !!element('agent').options.length;
  for (const id of ['agent', 'start', 'open-chat']) element(id).disabled = busy || !available;
  for (const id of ['scope', 'message']) element(id).disabled = busy;
  element('stop').hidden = !busy;
}

function displayChecks(container, review) {
  container.replaceChildren();
  for (const group of wordReviewGroups(review)) {
    if (!group.checks.length) continue;
    const section = document.createElement('details');
    section.open = group.status === 'invalid';
    const heading = document.createElement('summary');
    heading.textContent = `${group.title} · ${group.checks.length}`;
    section.append(heading);
    for (const check of group.checks) {
      const edit = review.edits[check.number - 1];
      const details = document.createElement('details');
      details.className = 'review-edit';
      details.open = Boolean(check.reason);
      const summary = document.createElement('summary');
      summary.textContent = `Правка №${check.number}`;
      if (typeof edit?.path === 'string' && edit.path) summary.textContent += ` · ${edit.path}`;
      details.append(summary);
      if (check.reason) {
        const reason = document.createElement('p');
        reason.className = 'review-issue';
        reason.textContent = check.reason;
        details.append(reason);
      }
      for (const [tag, value] of [
        ['span', check.matched_old && 'Исходный фрагмент уточнён по документу.'],
        ['del', check.matched_old ?? edit?.old], ['ins', edit?.new], ['span', edit?.comment],
      ]) {
        if (typeof value !== 'string' || !value) continue;
        const paragraph = document.createElement('p');
        paragraph.className = 'change';
        const content = document.createElement(tag);
        content.textContent = value;
        paragraph.append(content);
        details.append(paragraph);
      }
      section.append(details);
    }
    container.append(section);
  }
}

function displayApproval(event) {
  approval = event.id;
  const review = event.word_review;
  const list = element('approval-changes');
  element('approval-title').textContent = review ? 'Проверка правок' : 'Подтвердите действие';
  element('approval-description').textContent = review
    ? review.name
    : 'Разрешить агенту прочитать текст отправленного документа?';
  element('approve').textContent = review ? wordApprovalLabel(review) : 'Разрешить';
  element('repair').hidden = !review?.checks.some(check => check.status === 'invalid');
  if (review) {
    displayChecks(list, review);
    element('preflight-failure').hidden = true;
    showError();
  } else {
    list.replaceChildren();
  }
  element('approval').hidden = false;
  element('approval').scrollIntoView({block: 'nearest'});
  status('Агент ждёт подтверждения');
}

function displayAnswer(text) {
  element('answer').textContent = text;
  element('answer').hidden = !text;
  element('result').hidden = !text && !resultFile;
}

function displayFile(file, {snapshot, edits}, patches, correctedAnchors) {
  resultFile = file;
  applicable = snapshot && edits?.length && patches?.length === edits.length
    ? {snapshot, edits, patches, correctedAnchors} : null;
  element('apply').hidden = !applicable;
  element('file-name').textContent = file.name;
  element('file-name').hidden = false;
  element('downloads').hidden = false;
  element('result').hidden = false;
}

async function poll(current) {
  const {signal} = current.controller;
  while (true) {
    const batch = await request(wordRunsPath + '/' + current.id, {signal});
    signal.throwIfAborted();
    for (const event of batch.events) {
      switch (event.type) {
        case 'word_preflight':
          status('Проверяю все правки Word…');
          break;
        case 'confirmation':
          displayApproval(event);
          break;
        case 'confirmation_result':
          approval = null;
          element('approval').hidden = true;
          status(event.expired ? 'Подтверждение истекло' : event.repair ? 'Агент уточняет правки…' : 'Агент продолжает работу…');
          break;
        case 'skill_start':
          if (event.skill === 'office_redline') current.edits = event.input?.edits;
          status(event.skill === 'office_redline' ? 'Сохраняю DOCX с исправлениями…' : 'Читаю документ…');
          break;
        case 'skill_result':
          if (event.status === 'ok' && event.skill === 'office_redline' && event.output.file?.source === current.source) {
            displayFile(event.output.file, current, event.output.word_patch, event.output.word_corrected_anchors);
            showError();
          } else if (event.status === 'error') {
            if (event.word_review && !event.output?.repair_requested) {
              displayChecks(element('preflight-errors'), event.word_review);
              element('preflight-failure').hidden = false;
            }
            if (!event.output?.repair_requested) showError(event.output?.error || 'Операция с документом завершилась ошибкой.');
          }
          status('Агент готовит ответ…');
          break;
        case 'delta':
          displayAnswer(element('answer').textContent + event.text);
          break;
        case 'word_retry':
          displayAnswer('');
          status('Агент подготавливает исправления для Word…');
          break;
        case 'done':
          displayAnswer(event.content);
          break;
        case 'error':
          throw new Error(event.error);
      }
    }
    if (batch.done) return;
    await new Promise(resolve => setTimeout(resolve, 600));
  }
}

function clearResult() {
  chat.clear();
  element('preflight-failure').hidden = true;
  element('preflight-errors').replaceChildren();
  resultFile = null;
  applicable = null;
  element('apply').hidden = true;
  element('file-name').hidden = true;
  element('downloads').hidden = true;
  displayAnswer('');
}

function end(current) {
  if (operation !== current) return;
  operation = null;
  approval = null;
  element('approval').hidden = true;
  setBusy(false);
}

function cancelRun(current) {
  if (current.id) request(wordRunsPath + '/' + current.id + '/cancel', {body: {}, credential: current.credential}).catch(() => {});
}

function stop() {
  const current = operation;
  if (!current) return;
  current.controller.abort();
  cancelRun(current);
  end(current);
  status('Остановлено');
}

async function connect() {
  const {agents} = await request('/api/v1/word/agents');
  element('agent').replaceChildren(...agents.map(agentOption));
  element('token').value = '';
  element('connect').hidden = true;
  element('review').hidden = false;
  fitPromptHeight(element('message'));
  element('disconnect').hidden = false;
  setBusy(false);
  status(agents.length ? '' : 'Добавьте агента в aiagent, затем подключитесь снова.');
}

function resetConnection() {
  forgetSession(token);
  token = '';
  element('token').required = true;
}

element('connect').addEventListener('submit', async event => {
  event.preventDefault();
  const button = element('connect').querySelector('button');
  button.disabled = true;
  showError();
  try {
    const input = element('token');
    const code = input.value.trim();
    if (code) {
      const {session} = await request('/api/v1/word/pair', {body: {}, credential: code});
      forgetSession(token);
      token = session;
      input.value = '';
      input.required = false;
      if (element('remember').checked) {
        try { localStorage.setItem(sessionKey, session); }
        catch { showError('Word разрешил вход, но не разрешил запомнить сеанс.'); }
      }
    }
    await connect();
  } catch (error) {
    if (error.status === 401 || error.status === 403) resetConnection();
    showError(error.message);
  } finally {
    button.disabled = false;
  }
});

element('disconnect').addEventListener('click', () => {
  stop();
  request('/api/v1/word/disconnect', {body: {}}).catch(() => {});
  resetConnection();
  clearResult();
  showError();
  status('');
  element('review').hidden = element('disconnect').hidden = true;
  element('connect').hidden = false;
  element('token').focus();
});

function selectedScope() {
  return element('scope').querySelector('input:checked').value;
}
function describeScope() {
  element('scope-hint').textContent = scopeHints[selectedScope()];
}
element('scope').addEventListener('change', describeScope);
describeScope();

const prompt = element('message');
prompt.addEventListener('input', () => fitPromptHeight(prompt));
watchPromptWidth(prompt);

async function review(inChat) {
  if (operation || !token || !element('agent').value) return;
  const message = element('message').value.trim();
  if (!message) {
    showError('Опишите, что нужно изменить.');
    return;
  }
  const current = {controller: new AbortController(), credential: token};
  const {signal} = current.controller;
  operation = current;
  clearResult();
  showError();
  setBusy(true);
  try {
    const scope = selectedScope();
    current.snapshot = !inChat && canApply ? await readWordSnapshot(scope).catch(() => null) : null;
    signal.throwIfAborted();
    const file = await sendDocument(scope, signal, current.snapshot);
    current.source = file.id;
    signal.throwIfAborted();
    const body = {agent: element('agent').value, file_id: file.id, message};
    if (inChat) {
      status('Готовлю черновик…');
      const result = await request('/api/v1/word/drafts', {body, signal});
      signal.throwIfAborted();
      chat.open(result);
      status('Черновик готов. Проверьте и отправьте его в чате.');
      return;
    }
    status('Запускаю агента…');
    const launch = await request(wordRunsPath, {body});
    current.id = launch.run_id;
    if (signal.aborted) {
      cancelRun(current);
      return;
    }
    await poll(current);
    status(resultFile ? 'DOCX с исправлениями готов' : 'Агент завершил работу без файла с исправлениями');
  } catch (error) {
    if (!signal.aborted) {
      cancelRun(current);
      status('Запрос завершился ошибкой');
      showError(error.message);
    }
  } finally {
    end(current);
  }
}

element('review').addEventListener('input', chat.clear);
element('review').addEventListener('submit', event => {
  event.preventDefault();
  review(false);
});
element('open-chat').addEventListener('click', () => review(true));
element('stop').addEventListener('click', stop);

async function decide(approved, repair = false) {
  const current = operation;
  if (!current || !approval) return;
  const id = approval;
  element('approve').disabled = element('repair').disabled = element('reject').disabled = true;
  try {
    await request(`${wordRunsPath}/${current.id}/confirmations/${id}`, {body: {approved, repair}, signal: current.controller.signal});
    if (approval === id) {
      element('approval').hidden = true;
      status('Агент продолжает работу…');
    }
  } catch (error) {
    if (!current.controller.signal.aborted && approval === id) showError(error.message);
  } finally {
    element('approve').disabled = element('repair').disabled = element('reject').disabled = false;
  }
}

element('approve').addEventListener('click', () => decide(true));
element('repair').addEventListener('click', () => decide(false, true));
element('reject').addEventListener('click', () => decide(false));

async function openResult(inWord) {
  if (!resultFile) return;
  const file = resultFile;
  element('open').disabled = element('download').disabled = true;
  showError();
  try {
    const blob = await request(`${filesPath}/${file.id}/download`, {blob: true});
    if (inWord) {
      const uri = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
      await Word.run(async context => {
        const copy = context.application.createDocument(uri.split(',', 2)[1]);
        await context.sync();
        copy.open();
        await context.sync();
      });
    } else {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = file.name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
    }
  } catch (error) {
    showError(inWord ? 'Word не смог открыть копию. Скачайте DOCX кнопкой ниже.' : error.message);
  } finally {
    element('open').disabled = element('download').disabled = false;
  }
}

element('open').addEventListener('click', () => openResult(true));
element('download').addEventListener('click', () => openResult(false));

element('apply').addEventListener('click', async () => {
  if (!applicable) return;
  const {snapshot, edits, patches, correctedAnchors} = applicable;
  element('apply').disabled = true;
  showError();
  try {
    await applyWordEdits(snapshot, edits, patches, correctedAnchors);
    applicable = null;
    element('apply').hidden = true;
    status('Правки внесены в открытый документ. Проверьте их на вкладке «Рецензирование».');
  } catch (error) {
    showError(error.message || 'Проверьте текущий документ в режиме рецензирования.');
  } finally {
    element('apply').disabled = false;
  }
});

if (window.Office) {
  Office.onReady(async ({host}) => {
    if (host !== Office.HostType.Word) {
      status('Откройте эту панель из надстройки в Word.');
      return;
    }
    element('open').hidden = !window.Word || !Office.context.requirements.isSetSupported('WordApi', '1.3');
    canApply = !!window.Word && Office.context.requirements.isSetSupported('WordApi', '1.4');
    token = rememberedSession();
    if (token) {
      status('Восстанавливаю подключение…');
      try {
        await connect();
        return;
      } catch (error) {
        if (error.status === 401 || error.status === 403) resetConnection();
        else element('token').required = false;
        showError(error.status === 401 ? 'Подключение истекло. Скопируйте новый код из профиля.' : error.message);
      }
    }
    status('');
    element('connect').hidden = false;
  });
} else {
  status('Не удалось загрузить библиотеку Word. Откройте панель снова.');
}
