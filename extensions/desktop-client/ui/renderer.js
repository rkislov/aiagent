const $ = id => document.getElementById(id);
const ui = window.desktop;
const presets = {
  mask: ['Обезличивание документов', 'Проанализируй документы. Выдели существенные условия, риски и вопросы для уточнения.'],
  contract: ['Проверка договора', 'Проверь договор и связанные документы. Перечисли риски, спорные условия и вопросы для уточнения.'],
  summary: ['Сводка по документам', 'Подготовь краткую сводку документов. Выдели главные факты, сроки и обязательства.'],
};
const directDefaults = {
  openai: 'https://api.openai.com/v1',
  anthropic: 'https://api.anthropic.com/v1',
  gemini: 'https://generativelanguage.googleapis.com/v1beta',
};
const chatOrigin = provider => provider === 'direct' ? settings.directKind + ':' + settings.directAddress
  : provider === 'aiagent' ? settings.address : settings.localAddress;

let settings;
let screen = 'chat';
let busy = false;
let documents = [];
let workflow = null;
let draft;
let activeChat;
let chats = [];

try {
  const saved = JSON.parse(localStorage.getItem('chats') || '[]');
  if (Array.isArray(saved)) chats = saved;
} catch {
  // A damaged history does not prevent opening the workspace.
}

function openScreen(name) {
  screen = name;
  for (const id of ['chat', 'catalog', 'workflow']) $(id).hidden = id !== name;
  $('screen-title').textContent = {chat: 'Чат', catalog: 'Процессы', workflow: 'Приватный процесс'}[name];
}

function selectChat(chat = null) {
  activeChat = chat;
  if (chat) $('provider').value = chat.provider;
  $('message').value = '';
  openScreen('chat');
  drawChat();
  $('message').focus();
}

function drawChat() {
  const messages = activeChat?.messages || [];
  $('chat-empty').hidden = messages.length > 0;
  $('messages').replaceChildren(...messages.map(message => {
    const row = document.createElement('li');
    row.className = 'message ' + (message.role === 'user' ? 'user' : 'assistant');
    const author = document.createElement('strong');
    const sources = {ollama: 'Ollama', aiagent: 'aiagent', direct: 'Внешняя модель'};
    author.textContent = message.role === 'user' ? 'Вы' : sources[activeChat.provider];
    row.append(author, document.createTextNode('\n' + message.content));
    return row;
  }));
  $('messages').scrollTop = $('messages').scrollHeight;
  $('history').replaceChildren(...chats.map(chat => {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.dataset.idle = '';
    button.textContent = (chat.messages[0]?.content || 'Диалог').replace(/\s+/g, ' ').slice(0, 60);
    button.title = button.textContent;
    button.setAttribute('aria-pressed', String(chat.id === activeChat?.id));
    button.onclick = () => selectChat(chat);
    row.append(button);
    return row;
  }));
  controls();
}

function saveChats() {
  chats = [activeChat, ...chats.filter(chat => chat.id !== activeChat.id)];
  try {
    localStorage.setItem('chats', JSON.stringify(chats));
  } catch {
    status('Не удалось сохранить историю на диск. Текущий чат доступен до закрытия приложения.');
  }
  drawChat();
}

function status(text) {
  $('status').textContent = text;
  if ($('settings').open) $('settings-status').textContent = text;
  $('progress').hidden = !text && !busy;
}

function controls() {
  for (const element of document.querySelectorAll('[data-idle]')) element.disabled = busy;
  $('cancel').hidden = !busy;
  $('send').disabled = busy || !$('message').value.trim();
  $('process').disabled = busy || !$('confirmed').checked || !draft;
}

async function operation(label, action) {
  if (busy) return;
  busy = true;
  status(label);
  controls();
  try {
    await action();
  } catch (error) {
    status(error.message.replace(/^Error invoking remote method '[^']+': Error: /, ''));
  } finally {
    busy = false;
    controls();
    $('progress').hidden = !$('status').textContent;
  }
}

function clearDraft() {
  draft = undefined;
  $('review').hidden = true;
  $('result').hidden = true;
  $('answer').textContent = '';
  $('confirmed').checked = false;
  ui.invalidate().catch(error => status(error.message));
  controls();
}

function setPreset(key) {
  if (workflow !== key) {
    workflow = key;
    $('workflow-title').textContent = presets[key][0];
    $('task').value = presets[key][1];
    clearDraft();
  }
  $('resume').hidden = false;
  openScreen('workflow');
}

function drawDocuments() {
  $('documents').replaceChildren(...documents.map((file, index) => {
    const row = document.createElement('li');
    const text = document.createElement('span');
    text.textContent = file.name;
    const remove = document.createElement('button');
    remove.textContent = 'Убрать';
    remove.setAttribute('aria-label', 'Убрать ' + file.name);
    remove.dataset.idle = '';
    remove.onclick = () => {
      documents.splice(index, 1);
      clearDraft();
      drawDocuments();
    };
    row.append(text, remove);
    return row;
  }));
  controls();
}

function addDocuments(files) {
  if (!files.length) return;
  if (!workflow) setPreset('mask');
  else openScreen('workflow');
  documents.push(...files);
  clearDraft();
  drawDocuments();
}

function showDraft(value) {
  draft = value;
  $('replacement-count').textContent = 'Замен: ' + value.count +
    (value.unmatched ? '. Предложения без точного совпадения: ' + value.unmatched + '. Проверьте текст вручную.' : '.');
  $('masked-task').textContent = value.task;
  $('masked-document').textContent = value.document;
  $('confirmed').checked = false;
  $('review').hidden = false;
  controls();
}

function paintTheme(theme) {
  document.documentElement.dataset.theme = theme;
  for (const button of document.querySelectorAll('button[data-theme]')) button.setAttribute('aria-pressed', String(button.dataset.theme === theme));
}

function settingsValues() {
  return {...settings, localAddress: $('local-address').value, localModel: $('local-model').value,
    address: $('ai-address').value, model: $('ai-model').value,
    token: $('ai-token').value, clearToken: $('forget-token').checked,
    directKind: $('direct-kind').value, directAddress: $('direct-address').value, directModel: $('direct-model').value,
    directToken: $('direct-token').value, clearDirectToken: $('forget-direct-token').checked};
}

$('toggle-sidebar').onclick = () => {
  const collapsed = document.body.classList.toggle('compact');
  $('sidebar').hidden = collapsed;
  $('toggle-sidebar').setAttribute('aria-expanded', String(!collapsed));
};
$('new').onclick = () => selectChat();
$('catalog-link').onclick = () => openScreen('catalog');
$('resume').onclick = () => openScreen('workflow');
$('cancel').onclick = () => ui.cancel().catch(error => status(error.message));
$('message').oninput = controls;
$('provider').onchange = () => selectChat();
$('task').oninput = clearDraft;
$('pasted').oninput = clearDraft;
$('confirmed').onchange = controls;

$('chat-form').onsubmit = event => {
  event.preventDefault();
  const message = $('message').value.trim();
  if (!message) return;
  operation('Отправляю сообщение…', async () => {
    const provider = $('provider').value;
    if (!activeChat) activeChat = {
      id: crypto.randomUUID(), provider, address: chatOrigin(provider), messages: [],
    };
    if (activeChat.address !== chatOrigin(provider)) {
      throw new Error('Адрес подключения изменился. Для другого сервера начните новый диалог.');
    }
    const history = activeChat.messages.slice(-14);
    activeChat.messages.push({role: 'user', content: message});
    $('message').value = '';
    saveChats();
    const response = await ui.chat({message, provider, history, session: activeChat.id});
    activeChat.messages.push({role: 'assistant', content: response});
    saveChats();
    status('');
  });
};

for (const button of document.querySelectorAll('[data-workflow]')) button.onclick = () => setPreset(button.dataset.workflow);
const choose = () => operation('Открываю документы…', async () => {
  addDocuments(await ui.chooseDocuments());
  status('');
});
$('choose').onclick = $('attach').onclick = choose;

document.addEventListener('dragover', event => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  if (!busy && screen !== 'catalog' && !$('settings').open) {
    event.dataTransfer.dropEffect = 'copy';
    document.body.classList.add('dropping');
  }
});
document.addEventListener('dragleave', event => {
  if (!event.relatedTarget) document.body.classList.remove('dropping');
});
document.addEventListener('drop', event => {
  event.preventDefault();
  document.body.classList.remove('dropping');
  if (busy || $('settings').open || !event.dataTransfer.files.length) return;
  operation('Читаю документы на компьютере…', async () => {
    addDocuments(await ui.dropDocuments(...event.dataTransfer.files));
    status('');
  });
});

$('prepare').onclick = () => operation('Готовлю локальную проверку…', async () => {
  clearDraft();
  const sources = [...documents.map(item => item.text), ...($('pasted').value.trim() ? [$('pasted').value] : [])];
  const document = sources.length > 1 ? sources.map((text, index) => 'Документ ' + (index + 1) + '\n' + text).join('\n\n') : sources[0] || '';
  showDraft(await ui.prepare({task: $('task').value, document}));
  status('');
  $('review').scrollIntoView({block: 'start'});
});

$('conceal-form').onsubmit = event => {
  event.preventDefault();
  operation('Добавляю замену…', async () => {
    showDraft(await ui.conceal({id: draft.id, text: $('fragment').value}));
    $('fragment').value = '';
    status('');
  });
};

$('process').onclick = () => operation('Обрабатываю документ…', async () => {
  $('result').hidden = true;
  $('answer').textContent = await ui.process({id: draft.id, confirmed: $('confirmed').checked, provider: $('workflow-provider').value});
  $('result').hidden = false;
  status('');
  $('result').scrollIntoView({block: 'start'});
});
$('copy-result').onclick = () => operation('Копирую результат…', async () => {
  await ui.copyResult();
  status('Результат скопирован.');
});
$('export').onclick = () => operation('Сохраняю Word…', async () => status(await ui.saveWord() ? 'Документ сохранён.' : ''));

$('open-settings').onclick = () => {
  $('local-address').value = settings.localAddress;
  $('local-model').value = settings.localModel;
  $('ai-address').value = settings.address;
  $('ai-model').value = settings.model;
  $('ai-token').value = '';
  $('forget-token').checked = false;
  $('direct-kind').value = settings.directKind;
  $('direct-address').value = settings.directAddress;
  $('direct-model').value = settings.directModel;
  $('direct-token').value = '';
  $('forget-direct-token').checked = false;
  $('direct-token-state').textContent = settings.directTokenSaved ? 'Токен задан для этого API.' : 'Токен API не задан.';
  $('token-state').textContent = settings.tokenSaved ? 'Токен задан для этого адреса.' : 'Токен можно создать в профиле aiagent.';
  $('settings-status').textContent = '';
  $('settings').showModal();
};
$('close-settings').onclick = () => $('settings').close();
$('settings-form').onsubmit = event => {
  event.preventDefault();
  operation('Сохраняю настройки…', async () => {
    const values = settingsValues();
    const reply = await ui.saveSettings(values);
    settings = await ui.settings();
    $('ai-token').value = '';
    $('forget-token').checked = false;
    $('direct-token').value = '';
    $('forget-direct-token').checked = false;
    $('direct-token-state').textContent = reply.directTokenSaved ? 'Токен задан для этого API.' : 'Токен API не задан.';
    $('token-state').textContent = reply.tokenSaved ? 'Токен задан для этого адреса.' : 'Токен не задан.';
    clearDraft();
    status(reply.status);
  });
};

async function testConnection(local) {
  await operation(local ? 'Проверяю Ollama…' : 'Проверяю aiagent…', async () => {
    const names = local ? await ui.localModels() : await ui.remoteModels();
    const list = $(local ? 'local-models' : 'ai-models');
    list.replaceChildren(...names.map(name => { const option = document.createElement('option'); option.value = name; return option; }));
    status(names.length ? 'Подключение работает. Доступных моделей: ' + names.length + '.' : 'Подключение работает. Подходящих моделей пока нет.');
  });
}
$('test-local').onclick = () => testConnection(true);
$('test-remote').onclick = () => testConnection(false);
$('direct-kind').onchange = () => {
  $('direct-address').value = directDefaults[$('direct-kind').value];
  $('direct-model').value = '';
  $('direct-token').value = '';
  $('direct-models').replaceChildren();
};
$('test-direct').onclick = () => operation('Проверяю внешний API…', async () => {
  const names = await ui.directModels();
  $('direct-models').replaceChildren(...names.map(name => { const option = document.createElement('option'); option.value = name; return option; }));
  status(names.length ? 'API отвечает. Доступных моделей: ' + names.length + '.' : 'API отвечает, список моделей пуст.');
});
for (const button of document.querySelectorAll('button[data-theme]')) {
  button.onclick = () => operation('', async () => {
    settings.theme = await ui.setTheme(button.dataset.theme);
    paintTheme(settings.theme);
    status('');
  });
}
ui.onStatus(status);

ui.settings().then(value => {
  settings = value;
  paintTheme(settings.theme);
  drawChat();
}).catch(error => status(error.message));
