import React, {useEffect, useState} from 'react';
import {browserSupportsWebAuthn, startAuthentication, startRegistration} from '@simplewebauthn/browser';

async function request(path, method = 'GET', body) {
  const response = await fetch('/api/' + path, {
    method,
    headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json();
  if (!response.ok) {
    const error = new Error(typeof value.detail === 'string' ? value.detail : 'Проверьте введённые данные.');
    error.status = response.status;
    throw error;
  }
  return value;
}

const date = value => new Date(value * 1000).toLocaleDateString('ru-RU');
const vscodeDownload = '/static/aiagent-vscode-0.4.0.vsix';

export default function AccountAccess({kind, close, username, passkeysAvailable, startAdding = false}) {
  const passkeys = kind === 'passkeys';
  const canUseKey = passkeysAvailable && browserSupportsWebAuthn();
  const path = passkeys ? 'passkeys' : 'access-tokens';
  const [rows, setRows] = useState([]);
  const [label, setLabel] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [days, setDays] = useState(30);
  const [canRun, setCanRun] = useState(false);
  const [clientType, setClientType] = useState('api');
  const word = clientType === 'word';
  const vscode = clientType === 'vscode';
  const outlook = clientType === 'outlook';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [issued, setIssued] = useState(null);
  const [copied, setCopied] = useState(false);
  const [adding, setAdding] = useState(startAdding);
  const [usePassword, setUsePassword] = useState(false);
  const withPassword = passkeys || !canUseKey || usePassword;

  function load() {
    return request(path).then(setRows);
  }

  useEffect(() => {
    load().catch(error => setError(error.message));
  }, [path]);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    setIssued(null);
    setCopied(false);
    const name = label.trim();
    const proof = {password, code};
    let verifyingToken = false;
    setPassword('');
    setCode('');
    try {
      if (passkeys) {
        const optionsJSON = await request('passkeys/options', 'POST', {label: name, ...proof});
        const credential = await startRegistration({optionsJSON:{...optionsJSON,extensions:{...optionsJSON.extensions,prf:{}}}});
        await request('passkeys/verify', 'POST', {credential});
      } else {
        const draft = {label: name, can_run: !vscode && !outlook && canRun, word, vscode, outlook, days};
        let created;
        if (withPassword) {
          created = await request(path, 'POST', {...draft, username, ...proof});
        } else {
          const optionsJSON = await request(path + '/passkey/options', 'POST', draft);
          const credential = await startAuthentication({optionsJSON});
          verifyingToken = true;
          created = await request(path + '/passkey/verify', 'POST', {draft, credential});
        }
        setIssued(created.word_connection
          ? {value: created.word_connection, type: 'word'}
          : {value: created.token, type: clientType});
        setClientType('api');
      }
      setAdding(false);
      setUsePassword(false);
      setLabel('');
      await load();
    } catch (error) {
      if (!withPassword && (!verifyingToken || error.status === 403)) setUsePassword(true);
      setError(error.name === 'NotAllowedError' ? 'Подтверждение на устройстве отменено, истекло или подходящий ключ недоступен.' : error.message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(row) {
    if (!window.confirm(passkeys
      ? 'Удалить ключ доступа и завершить остальные сеансы входа?'
      : 'Отозвать токен и остановить его активные запуски?')) return;
    setBusy(true);
    setError('');
    try {
      await request(path + '/' + row.id, 'DELETE', {});
      setIssued(null);
      await load();
    } catch (error) {
      setError(error.message);
    } finally {
      setBusy(false);
    }
  }

  return <main className="workspace-page account-access-page">
    <header className="page-heading">
      <div>
        <h1>{passkeys ? 'Ключи доступа' : 'Токены API и MCP'}</h1>
        <p>{passkeys
          ? 'Устройство подтверждает вход лицом, отпечатком или PIN.'
          : 'Личные токены для внешних приложений и MCP-клиентов.'}</p>
      </div>
      <button className="button secondary" disabled={busy} onClick={close}>Назад</button>
    </header>
    {error && <p className="panel" role="alert">{error}</p>}
    {!passkeys && <section className="panel">
      <h2>Подключение клиента</h2>
      <label>MCP Streamable HTTP<input readOnly value={location.origin + '/mcp'}/></label>
      <label>API<input readOnly value={location.origin + '/api/v1'}/></label>
      <p className="muted">Передавайте токен в заголовке <code>Authorization: Bearer</code>.</p>
      <div className="button-row">
        <button className="button secondary" disabled={busy || adding} onClick={() => {
          setLabel('Word');
          setClientType('word');
          setAdding(true);
        }}>Создать подключение для Word</button>
        <a className="button secondary" href="/word/aiagent-word.zip" download>Скачать надстройку с инструкциями</a>
      </div>
      <p className="muted">
        Установка Word · <a href="/static/word-install-windows.txt" target="_blank" rel="noreferrer">Windows</a>
        {' · '}<a href="/static/word-install-macos.txt" target="_blank" rel="noreferrer">macOS</a>
        {' · '}<a href="/word/manifest.xml" download>Манифест XML</a>
      </p>
      <div className="button-row">
        <button className="button secondary" disabled={busy || adding} onClick={() => {
          setLabel('VS Code');
          setClientType('vscode');
          setAdding(true);
        }}>Создать токен для VS Code</button>
        <a className="button secondary" download href={vscodeDownload}>Скачать расширение VS Code (.vsix)</a>
      </div>
      <div className="button-row">
        <button className="button secondary" disabled={busy || adding} onClick={() => {
          setLabel('Outlook');
          setClientType('outlook');
          setAdding(true);
        }}>Создать токен для Outlook</button>
        <a className="button secondary" href="/outlook/manifest.xml" download>Скачать манифест Outlook</a>
        <a className="button secondary" href="/outlook/panel" target="_blank" rel="noreferrer">Разобрать письмо в браузере</a>
      </div>
      <p className="muted"><a href="https://aka.ms/olksideload" target="_blank" rel="noreferrer">Установить манифест в Outlook</a></p>
    </section>}
    {issued && <section className="panel">
      <h2>{issued.type === 'word' ? 'Подключение для Word' : issued.type === 'vscode' ? 'Токен для VS Code' : issued.type === 'outlook' ? 'Токен для Outlook' : 'Новый токен'}</h2>
      <p>{issued.type === 'word'
        ? 'Вставьте код в панель Word в течение 10 минут. На личном устройстве отметьте «Запомнить на этом устройстве».'
        : issued.type === 'vscode'
          ? 'Вставьте токен в команду «aiagent: Подключиться к серверу» в VS Code. Токен показывается один раз.'
          : issued.type === 'outlook'
            ? 'Вставьте токен в панель «aiagent для Outlook». Токен показывается один раз.'
            : 'Скопируйте токен сейчас. Он показывается один раз.'}</p>
      <label>{issued.type === 'word' ? 'Одноразовый код' : 'Токен'}<input readOnly value={issued.value} onFocus={event => event.target.select()} autoComplete="off"/></label>
      <button className="button secondary" onClick={async () => {
        try {
          await navigator.clipboard.writeText(issued.value);
          setCopied(true);
        } catch {
          setError('Выделите значение в поле и скопируйте его.');
        }
      }}>{copied ? 'Скопировано' : issued.type === 'word' ? 'Копировать подключение для Word' : 'Копировать токен'}</button>
    </section>}
    <section className="panel">
      <div className="panel-heading">
        <h2>{passkeys ? 'Ваши устройства' : 'Ваши токены'}</h2>
        <button className="button primary" disabled={busy || adding || (passkeys && !browserSupportsWebAuthn())}
                onClick={() => setAdding(true)}>{passkeys ? 'Добавить ключ' : 'Создать токен'}</button>
      </div>
      {!rows.length && <p className="muted">{passkeys ? 'Ключи пока не добавлены.' : 'Токены пока не созданы.'}</p>}
      {rows.map(row => <div key={row.id} className="account-access-row">
        <div><strong>{row.label}</strong><p className="muted">{passkeys
          ? (row.last_used ? 'Последний вход ' + date(row.last_used) : 'Добавлен ' + date(row.created))
          : (row.word ? 'Надстройка Word' : row.vscode ? 'Расширение VS Code' : row.outlook ? 'Надстройка Outlook' : row.can_run ? 'Просмотр и запуск' : 'Просмотр') + ' · до ' + date(row.expires)}</p></div>
        <button className="button secondary" disabled={busy} onClick={() => remove(row)}>{passkeys ? 'Удалить' : 'Отозвать'}</button>
      </div>)}
      {adding && <form className="account-access-form" onSubmit={submit}>
        <label>{passkeys ? 'Название устройства или ключа' : 'Название клиента'}
          <input required autoFocus disabled={busy} maxLength={80} value={label} onChange={event => setLabel(event.target.value)}/>
        </label>
        {!passkeys && <>
          <label>Срок действия, дней<input type="number" min={1} max={365} required disabled={busy} value={days}
            onChange={event => setDays(Number(event.target.value))}/></label>
          {vscode ? <p className="muted">Токен открывает список агентов и позволяет отправлять код на разбор из VS Code.</p>
            : outlook ? <p className="muted">Токен разрешает анализ писем, переданных пользователем из Outlook или браузера.</p> : <>
            <label className="checkbox-label"><input type="checkbox" checked={canRun||word} disabled={busy || word}
              onChange={event => setCanRun(event.target.checked)}/>Разрешить запуск агентов и моделей</label>
            <label className="checkbox-label"><input type="checkbox" disabled={busy} checked={word}
              onChange={event => setClientType(event.target.checked ? 'word' : 'api')}/>Надстройка Word с доступом к личным DOCX и подтверждениями в Word</label>
          </>}
        </>}
        {withPassword && <>
          {!passkeys && <label>Логин<input readOnly autoComplete="username" value={username}/></label>}
          <label>Пароль<input required disabled={busy} type="password" autoComplete="current-password" value={password}
            onChange={event => setPassword(event.target.value)}/></label>
          <label>Код 2FA или резервный код<input required disabled={busy} autoComplete="one-time-code" value={code}
            onChange={event => setCode(event.target.value)}/></label>
        </>}
        <div className="button-row">
          <button className="button primary" disabled={busy}>{busy ? 'Подтверждение…' : passkeys
            ? 'Подтвердить на устройстве' : withPassword ? 'Подтвердить выпуск' : 'Подтвердить ключом доступа'}</button>
          {!passkeys && canUseKey && <button type="button" className="button secondary" disabled={busy}
            onClick={() => {setUsePassword(!usePassword); setPassword(''); setCode(''); setError('');}}>
            {usePassword ? 'Использовать ключ доступа' : 'Использовать пароль и 2FA'}
          </button>}
          <button type="button" className="button secondary" disabled={busy}
            onClick={() => {setAdding(false); setPassword(''); setCode(''); setClientType('api'); setUsePassword(false);}}>Отмена</button>
        </div>
      </form>}
    </section>
  </main>;
}
