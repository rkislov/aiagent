import {nativeReader, nativePermission, supportsNativeReader} from './native.mjs';
import {garantSetupPermission} from './garant.mjs';

const button = document.querySelector('#enable');
const status = document.querySelector('#status');
const instructions = document.querySelector('#instructions');
const {os} = await chrome.runtime.getPlatformInfo();
const supported = supportsNativeReader(os);
instructions.textContent = os === 'win'
  ? 'Запустите windows\\Install.cmd из распакованного архива расширения, затем подключите помощник здесь. Для Windows нужен Chrome 138 или новее.'
  : os === 'mac'
    ? 'Установите помощник из папки macos в архиве расширения. Затем разрешите «aiagent KAD Reader» в разделе «Конфиденциальность и безопасность → Универсальный доступ».'
    : 'Автоматическое чтение PDF доступно в Chrome на Windows и macOS.';
button.disabled = !supported;
const messages = {
  available: 'Помощник готов. Вернитесь в диалог aiagent.',
  missing: 'Chrome не смог запустить помощник. Установите его по инструкции в архиве.',
  permission: 'Разрешите «aiagent KAD Reader» в настройках macOS, затем нажмите кнопку ещё раз.',
};

async function show() {
  const allowed = await chrome.permissions.contains(nativePermission);
  if (!allowed) return;
  status.textContent = messages[(await nativeReader('status')).status];
}

button.addEventListener('click', async () => {
  button.disabled = true;
  try {
    if (!await chrome.permissions.request(nativePermission)) {
      status.textContent = 'Для автоматического чтения нужно разрешить Chrome связь с помощником.';
      return;
    }
    status.textContent = messages[(await nativeReader(os === 'mac' ? 'prompt' : 'status')).status];
  } finally {
    button.disabled = false;
  }
});

if (supported) void show();

const garantButton = document.querySelector('#enable-garant');
const garantStatus = document.querySelector('#garant-status');
function showGarant(allowed) {
  if (allowed) {
    garantStatus.textContent = 'Доступ разрешён. Вернитесь в aiagent.';
    garantButton.disabled = true;
  }
}
garantButton.addEventListener('click', async () => {
  try {showGarant(await chrome.permissions.request(garantSetupPermission));}
  catch {garantStatus.textContent = 'Chrome не смог выдать доступ. Повторите на этой странице.';}
});
void chrome.permissions.contains(garantSetupPermission).then(showGarant);
