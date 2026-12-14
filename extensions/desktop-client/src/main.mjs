import {app, BrowserWindow, clipboard, dialog, ipcMain, nativeTheme, safeStorage} from 'electron';
import {createHash, randomUUID} from 'node:crypto';
import {readFile, writeFile, rename, rm} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';
import {Worker} from 'node:worker_threads';
import {checkedSettings, clientRequest, DEFAULT_SETTINGS, directAccount, directModels, directReply, localModels, localReply, remoteRun} from './api.mjs';
import {prepare} from './privacy.mjs';
import {exportWord} from './documents.mjs';

const ui = new URL('../ui/index.html', import.meta.url);
const request = clientRequest();
const memoryTokens = new Map();
let window;
let settings = DEFAULT_SETTINGS;
let activity;
let revision = 0;
let reviewed;
let result;

const pathFor = name => join(app.getPath('userData'), name);
const credentialPath = address => pathFor('key-' + createHash('sha256').update(address).digest('hex'));
const progress = text => { if (window && !window.isDestroyed()) window.webContents.send('status', text); };

async function atomicWrite(path, content) {
  const temp = path + '.' + randomUUID() + '.tmp';
  try {
    await writeFile(temp, content, {mode: 0o600, flag: 'wx'});
    await rename(temp, path);
  } finally {
    await rm(temp, {force: true}).catch(() => {});
  }
}

async function tokenFor(address) {
  if (memoryTokens.has(address)) return memoryTokens.get(address);
  try {
    const {result: token} = await safeStorage.decryptStringAsync(await readFile(credentialPath(address)));
    memoryTokens.set(address, token);
    return token;
  } catch {
    return '';
  }
}

async function setToken(address, token, generic = false) {
  if (generic ? !/^[\x21-\x7e]{1,4096}$/.test(token) : !/^aia_[A-Za-z0-9_-]{43}$/.test(token)) {
    throw new Error(generic ? 'Укажите токен API без пробелов.' : 'Вставьте личный токен формата aia_… из профиля aiagent.');
  }
  memoryTokens.set(address, token);
  try {
    const secure = await safeStorage.isAsyncEncryptionAvailable();
    const backend = process.platform === 'linux' ? safeStorage.getSelectedStorageBackend() : '';
    if (!secure || backend === 'unknown' || backend === 'basic_text') throw new Error();
    await atomicWrite(credentialPath(address), await safeStorage.encryptStringAsync(token));
    return true;
  } catch {
    await rm(credentialPath(address), {force: true});
    return false;
  }
}

function invalidate() {
  revision++;
  reviewed = undefined;
  result = undefined;
}

function handle(channel, callback) {
  ipcMain.handle(channel, async (event, ...args) => {
    if (!window || event.sender !== window.webContents || event.senderFrame?.url !== ui.href) {
      return {error: 'Запрос получен из неизвестного окна.'};
    }
    try {
      return {value: await callback(...args)};
    } catch (error) {
      return {error: error.name === 'AbortError' || activity?.signal.aborted ? 'Операция остановлена.' : error.message};
    }
  });
}

async function run(operation) {
  if (activity) throw new Error('Дождитесь завершения текущей операции.');
  const current = new AbortController();
  activity = current;
  try {
    return await operation(current.signal);
  } finally {
    activity = undefined;
  }
}

async function loadFiles(paths, signal) {
  if (!Array.isArray(paths) || paths.length > 12 || paths.some(path => typeof path !== 'string' || !path)) {
    throw new Error('Добавьте до 12 файлов за один раз.');
  }
  if (!paths.length) return [];
  const worker = new Worker(new URL('document-worker.mjs', import.meta.url), {workerData: paths});
  try {
    const documents = await new Promise((resolve, reject) => {
      const stop = () => reject(signal.reason);
      signal.addEventListener('abort', stop, {once: true});
      worker.once('message', data => data.error ? reject(new Error(data.error)) : resolve(data.documents));
      worker.once('error', reject);
      worker.once('exit', () => reject(new Error('Не удалось прочитать документы.')));
    });
    signal.throwIfAborted();
    if (documents.reduce((total, doc) => total + doc.text.length, 0) > 100_000) {
      throw new Error('Общий объём документов превышает 100 000 знаков.');
    }
    return documents;
  } finally {
    await worker.terminate();
  }
}

function registerHandlers() {
  handle('settings:read', async () => ({...settings, tokenSaved: Boolean(await tokenFor(settings.address)),
    directTokenSaved: Boolean(await tokenFor(directAccount(settings)))}));
  handle('settings:theme', async theme => {
    if (activity) throw new Error('Дождитесь завершения текущей операции.');
    const updated = checkedSettings({...settings, theme});
    await atomicWrite(pathFor('settings.json'), JSON.stringify(updated));
    settings = updated;
    nativeTheme.themeSource = theme === 'auto' ? 'system' : theme;
    return theme;
  });
  handle('settings:save', async input => {
    if (activity) throw new Error('Завершите текущую операцию перед изменением настроек.');
    const {token, clearToken, directToken, clearDirectToken, ...fields} = input;
    const updated = checkedSettings(fields);
    let status = 'Настройки сохранены.';
    if (clearToken) {
      await rm(credentialPath(updated.address), {force: true});
      memoryTokens.delete(updated.address);
    } else if (token?.trim()) {
      if (!(await setToken(updated.address, token.trim()))) status = 'Токен доступен до закрытия приложения. Защищённое хранилище недоступно.';
    }
    const direct = directAccount(updated);
    if (clearDirectToken) {
      await rm(credentialPath(direct), {force: true});
      memoryTokens.delete(direct);
    } else if (directToken?.trim()) {
      if (!(await setToken(direct, directToken.trim(), true))) status = 'Токен доступен до закрытия приложения. Защищённое хранилище недоступно.';
    }
    await atomicWrite(pathFor('settings.json'), JSON.stringify(updated));
    settings = updated;
    nativeTheme.themeSource = settings.theme === 'auto' ? 'system' : settings.theme;
    invalidate();
    return {status, tokenSaved: Boolean(await tokenFor(settings.address)), directTokenSaved: Boolean(await tokenFor(direct))};
  });
  handle('settings:local-models', () => run(signal => localModels(request, settings, signal)));
  handle('settings:remote-models', () => run(async signal => {
    const token = await tokenFor(settings.address);
    if (!token) throw new Error('Сначала сохраните токен aiagent.');
    const reply = await request(settings.address, '/api/v1/models', {token, signal});
    return reply.models.filter(item => !item.id.startsWith('demo:')).map(item => item.id);
  }));
  handle('settings:direct-models', () => run(async signal =>
    directModels(request, settings, await tokenFor(directAccount(settings)), signal)));
  handle('documents:choose', () => run(async signal => {
    const selected = await dialog.showOpenDialog(window, {
      properties: ['openFile', 'multiSelections'], filters: [{name: 'Документы', extensions: ['txt', 'docx', 'pdf']}],
    });
    if (selected.canceled) return [];
    return loadFiles(selected.filePaths, signal);
  }));
  handle('documents:drop', paths => run(signal => loadFiles(paths, signal)));
  handle('privacy:invalidate', invalidate);
  handle('privacy:prepare', input => run(async signal => {
    invalidate();
    const startingRevision = revision;
    const draft = await prepare(request, settings, input, signal, progress);
    signal.throwIfAborted();
    if (revision !== startingRevision) throw new Error('Текст изменился. Подготовьте замены ещё раз.');
    reviewed = {id: randomUUID(), draft};
    return {id: reviewed.id, ...draft.preview()};
  }));
  handle('privacy:conceal', ({id, text}) => {
    if (activity || !reviewed || id !== reviewed.id) throw new Error('Подготовьте актуальные замены.');
    return {id, ...reviewed.draft.conceal(text)};
  });
  handle('privacy:send', ({id, confirmed, provider}) => run(async signal => {
    if (!confirmed || !reviewed || reviewed.id !== id) throw new Error('Подтвердите проверку текста.');
    const {draft} = reviewed;
    const snapshot = revision;
    const payload = draft.payload();
    progress(provider === 'ollama' ? 'Ollama обрабатывает документ локально…' : 'Модель обрабатывает обезличенный текст…');
    let answer;
    if (provider === 'aiagent') {
      answer = await remoteRun(request, {settings, token: await tokenFor(settings.address), payload, signal, progress});
    } else {
      const messages = [{role: 'user', content: payload.message}];
      answer = provider === 'direct'
        ? await directReply(request, settings, await tokenFor(directAccount(settings)), messages, signal)
        : await localReply(request, settings, messages, signal);
    }
    signal.throwIfAborted();
    if (snapshot !== revision) throw new Error('Текст изменился. Результат устарел.');
    result = draft.restore(answer);
    return result;
  }));
  handle('privacy:save', () => run(async signal => {
    const value = result;
    if (!value) throw new Error('Сначала получите результат.');
    const selected = await dialog.showSaveDialog(window, {
      defaultPath: 'Результат aiagent.docx', filters: [{name: 'Документ Word', extensions: ['docx']}],
    });
    signal.throwIfAborted();
    if (selected.canceled) return false;
    await atomicWrite(selected.filePath, exportWord(value));
    return true;
  }));
  handle('privacy:copy', () => {
    if (!result) throw new Error('Сначала получите результат.');
    clipboard.writeText(result);
  });
  handle('chat:send', input => run(async signal => {
    const message = input.message.trim();
    if (!message || message.length > 100_000) throw new Error('Введите сообщение до 100 000 знаков.');
    if (input.provider === 'aiagent') {
      if (!/^[a-zA-Z0-9_-]{1,40}$/.test(input.session)) throw new Error('Откройте новый диалог.');
      progress('aiagent готовит ответ…');
      return remoteRun(request, {
        settings, token: await tokenFor(settings.address), payload: {message, session_id: input.session}, signal, progress,
      });
    }
    progress(input.provider === 'direct' ? 'Внешняя модель готовит ответ…' : 'Ollama готовит ответ…');
    const messages = input.history.slice(-14).filter(item => item.role === 'user' || item.role === 'assistant')
      .map(item => ({role: item.role, content: String(item.content).slice(0, 4000)}));
    messages.push({role: 'user', content: message});
    return input.provider === 'direct'
      ? directReply(request, settings, await tokenFor(directAccount(settings)), messages, signal)
      : localReply(request, settings, messages, signal);
  }));
  handle('cancel', () => activity?.abort());
}

async function openWindow() {
  window = new BrowserWindow({
    title: 'aiagent', width: 1160, height: 760, minWidth: 620, minHeight: 520, autoHideMenuBar: true,
    icon: fileURLToPath(new URL('../ui/icon.png', import.meta.url)),
    webPreferences: {
      preload: fileURLToPath(new URL('preload.cjs', import.meta.url)),
      contextIsolation: true, sandbox: true, nodeIntegration: false,
    },
  });
  window.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  window.webContents.on('will-navigate', event => event.preventDefault());
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  window.on('closed', () => {
    activity?.abort();
    invalidate();
    window = undefined;
  });
  await window.loadURL(ui.href);
}

app.setName('aiagent Desktop');
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => { if (window?.isMinimized()) window.restore(); window?.focus(); });
  app.whenReady().then(async () => {
    try {
      settings = checkedSettings(JSON.parse(await readFile(pathFor('settings.json'), 'utf8')));
    } catch {
      settings = DEFAULT_SETTINGS;
    }
    nativeTheme.themeSource = settings.theme === 'auto' ? 'system' : settings.theme;
    registerHandlers();
    await openWindow();
  });
  app.on('window-all-closed', () => app.quit());
}
