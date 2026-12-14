import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

const [executable, ...launcherArgs] = process.argv.slice(2);
if (!executable) throw new Error('Specify the desktop executable.');
const profile = await mkdtemp(join(tmpdir(), 'aiagent-desktop-smoke-'));
const reserve = createServer();
await new Promise(resolve => reserve.listen(0, '127.0.0.1', resolve));
const port = reserve.address().port;
await new Promise(resolve => reserve.close(resolve));

const requests = [];
const ollama = createServer(async (req, res) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  const body = raw ? JSON.parse(raw) : {};
  requests.push({url: req.url, body});
  res.setHeader('content-type', 'application/json');
  if (req.url === '/api/tags') return res.end(JSON.stringify({models: [{name: 'llama3.1:8b', details: {format: 'gguf'}}]}));
  if (req.url === '/api/show') return res.end(JSON.stringify({details: {format: 'gguf'}, capabilities: ['completion']}));
  const content = body.format
    ? JSON.stringify({entities: []})
    : body.messages.at(-1).content.includes('[[AIA-')
      ? body.messages.at(-1).content
      : 'Проверочный ответ Ollama.';
  res.end(JSON.stringify({done: true, message: {content}}));
});
await new Promise(resolve => ollama.listen(0, '127.0.0.1', resolve));

const processUnderTest = spawn(executable, [...launcherArgs, '--remote-debugging-port=' + port,
  '--remote-debugging-address=127.0.0.1', '--user-data-dir=' + profile], {
  env: {...process.env, ELECTRON_LOG_LEVEL: 'warn'}, stdio: ['ignore', 'ignore', 'pipe'],
});
let logs = '';
processUnderTest.stderr.on('data', chunk => { logs = (logs + chunk).slice(-6000); });
let terminated = false;
const finished = new Promise(resolve => {
  processUnderTest.once('exit', () => { terminated = true; resolve(); });
  processUnderTest.once('error', error => { logs += error.message; terminated = true; resolve(); });
});
let socket;

async function eventually(fn, label) {
  for (let attempt = 0; attempt < 120; attempt++) {
    if (terminated) throw new Error('Desktop exited: ' + logs);
    const value = await fn().catch(error => {
      if (error instanceof assert.AssertionError) throw error;
      return null;
    });
    if (value) return value;
    await delay(100);
  }
  throw new Error(label + '\n' + logs);
}

try {
  const page = await eventually(async () => {
    const response = await fetch('http://127.0.0.1:' + port + '/json/list', {signal: AbortSignal.timeout(1000)});
    return (await response.json()).find(item => item.url.endsWith('/ui/index.html'));
  }, 'Desktop did not expose a page.');
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once: true});
    socket.addEventListener('error', reject, {once: true});
  });
  let id = 0;
  async function evaluate(expression) {
    const key = ++id;
    const reply = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        socket.removeEventListener('message', receive);
        reject(new Error('Timed out evaluating desktop UI'));
      }, 2400);
      function receive(event) {
        const message = JSON.parse(event.data);
        if (message.id !== key) return;
        clearTimeout(timeout);
        socket.removeEventListener('message', receive);
        resolve(message.result);
      }
      socket.addEventListener('message', receive);
      socket.send(JSON.stringify({id: key, method: 'Runtime.evaluate', params: {expression, returnByValue: true}}));
    });
    assert(!reply.exceptionDetails, JSON.stringify(reply.exceptionDetails));
    return reply.result.value;
  }
  await eventually(() => evaluate('typeof desktop === "object" && typeof require === "undefined" && document.querySelector("button[data-theme][aria-pressed=true]") !== null'), 'Desktop UI did not finish loading.');
  await evaluate(`(() => {
    document.querySelector('#open-settings').click();
    document.querySelector('#local-address').value = 'http://127.0.0.1:${ollama.address().port}';
    document.querySelector('#settings-form').requestSubmit();
  })()`);
  await eventually(() => evaluate('document.querySelector("#settings-status").textContent.includes("сохранены")'), 'Could not save settings.');
  await evaluate(`(() => {
    document.querySelector('#close-settings').click();
    const input = document.querySelector('#message');
    input.value = 'Привет';
    input.dispatchEvent(new Event('input'));
    document.querySelector('#send').click();
  })()`);
  await eventually(() => evaluate('document.querySelector("#messages").textContent.includes("Проверочный ответ Ollama")'), 'Local chat did not answer.');
  await evaluate(`(() => {
    document.querySelector('#catalog-link').click();
    document.querySelector('[data-workflow="mask"]').click();
    document.querySelector('#pasted').value = 'Контакт test@example.test. Поставка согласована.';
    document.querySelector('#workflow-provider').value = 'ollama';
    document.querySelector('#prepare').click();
  })()`);
  await eventually(() => evaluate('!document.querySelector("#review").hidden'), 'Could not prepare replacements.');
  assert(!(await evaluate('document.querySelector("#masked-document").textContent')).includes('test@example.test'));
  await evaluate(`(() => {
    document.querySelector('#confirmed').click();
    document.querySelector('#process').click();
  })()`);
  await eventually(() => evaluate('!document.querySelector("#result").hidden'), 'Could not process reviewed document.');
  assert((await evaluate('document.querySelector("#answer").textContent')).includes('test@example.test'));
  assert(!requests.at(-1).body.messages.at(-1).content.includes('test@example.test'));
  console.log('Desktop launch, settings, local chat, review and restoration verified.');
} finally {
  socket?.close();
  if (!terminated) {
    processUnderTest.kill();
    const timer = setTimeout(() => { if (!terminated) processUnderTest.kill('SIGKILL'); }, 2500);
    await finished;
    clearTimeout(timer);
  }
  ollama.closeAllConnections();
  await new Promise(resolve => ollama.close(resolve));
  await rm(profile, {recursive: true, force: true, maxRetries: 3, retryDelay: 200});
}
