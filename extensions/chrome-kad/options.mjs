import {nativeReader, nativePermission} from './native.mjs';

const button = document.querySelector('#enable');
const status = document.querySelector('#status');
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
    status.textContent = messages[(await nativeReader('prompt')).status];
  } finally {
    button.disabled = false;
  }
});

void show();
