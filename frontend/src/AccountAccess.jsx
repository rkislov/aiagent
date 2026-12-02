import React, {useEffect, useState} from 'react';
import {browserSupportsWebAuthn, startRegistration} from '@simplewebauthn/browser';

async function request(path, method = 'GET', body) {
  const response = await fetch('/api/' + path, {
    method,
    headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : 'Проверьте введённые данные.');
  return value;
}

const date = value => new Date(value * 1000).toLocaleDateString('ru-RU');

export default function AccountAccess({kind, close, startAdding = false}) {
  const passkeys = kind === 'passkeys';
  const path = passkeys ? 'passkeys' : 'access-tokens';
  const [rows, setRows] = useState([]);
  const [label, setLabel] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [days, setDays] = useState(30);
  const [canRun, setCanRun] = useState(false);
  const [word, setWord] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [issued, setIssued] = useState(null);
  const [copied, setCopied] = useState(false);
  const [adding, setAdding] = useState(startAdding);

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
    const proof = {label: label.trim(), password, code};
    setPassword('');
    setCode('');
    try {
      if (passkeys) {
        const optionsJSON = await request('passkeys/options', 'POST', proof);
        const credential = await startRegistration({optionsJSON});
        await request('passkeys/verify', 'POST', {credential});
      } else {
        const created = await request(path, 'POST', {...proof, can_run: canRun, word, days});
        setIssued(created.word_connection
          ? {value: created.word_connection, word: true}
          : {value: created.token, word: false});
        setWord(false);
      }
      setAdding(false);
      setLabel('');
      await load();
    } catch (error) {
      setError(error.name === 'NotAllowedError' ? 'Подтверждение на устройстве отменено или истекло.' : error.message);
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
      <button className="button secondary" onClick={close}>Назад</button>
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
          setWord(true);
          setAdding(true);
        }}>Создать подключение для Word</button>
        <a className="button secondary" href="/word/aiagent-word.zip" download>Скачать надстройку с инструкциями</a>
      </div>
      <p className="muted">
        Установка Word · <a href="/static/word-install-windows.txt" target="_blank" rel="noreferrer">Windows</a>
        {' · '}<a href="/static/word-install-macos.txt" target="_blank" rel="noreferrer">macOS</a>
        {' · '}<a href="/word/manifest.xml" download>Манифест XML</a>
      </p>
    </section>}
    {issued && <section className="panel">
      <h2>{issued.word ? 'Подключение для Word' : 'Новый токен'}</h2>
      <p>{issued.word ? 'Вставьте код в панель Word в течение 10 минут. На личном устройстве отметьте «Запомнить на этом устройстве».' : 'Скопируйте токен сейчас. Он показывается один раз.'}</p>
      <label>{issued.word ? 'Одноразовый код' : 'Токен'}<input readOnly value={issued.value} onFocus={event => event.target.select()} autoComplete="off"/></label>
      <button className="button secondary" onClick={async () => {
        try {
          await navigator.clipboard.writeText(issued.value);
          setCopied(true);
        } catch {
          setError('Выделите значение в поле и скопируйте его.');
        }
      }}>{copied ? 'Скопировано' : issued.word ? 'Копировать подключение для Word' : 'Копировать токен'}</button>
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
          : (row.word ? 'Надстройка Word' : row.can_run ? 'Просмотр и запуск' : 'Просмотр') + ' · до ' + date(row.expires)}</p></div>
        <button className="button secondary" disabled={busy} onClick={() => remove(row)}>{passkeys ? 'Удалить' : 'Отозвать'}</button>
      </div>)}
      {adding && <form className="account-access-form" onSubmit={submit}>
        <label>{passkeys ? 'Название устройства или ключа' : 'Название клиента'}
          <input required autoFocus maxLength={80} value={label} onChange={event => setLabel(event.target.value)}/>
        </label>
        {!passkeys && <>
          <label>Срок действия, дней<input type="number" min={1} max={365} required value={days}
            onChange={event => setDays(Number(event.target.value))}/></label>
          <label className="checkbox-label"><input type="checkbox" checked={canRun||word} disabled={word}
            onChange={event => setCanRun(event.target.checked)}/>Разрешить запуск агентов и моделей</label>
          <label className="checkbox-label"><input type="checkbox" checked={word}
            onChange={event => setWord(event.target.checked)}/>Надстройка Word с доступом к личным DOCX и подтверждениями в Word</label>
        </>}
        <label>Пароль<input required type="password" autoComplete="current-password" value={password}
          onChange={event => setPassword(event.target.value)}/></label>
        <label>Код 2FA или резервный код<input required autoComplete="one-time-code" value={code}
          onChange={event => setCode(event.target.value)}/></label>
        <div className="button-row">
          <button className="button primary" disabled={busy}>{passkeys ? 'Подтвердить на устройстве' : 'Создать токен'}</button>
          <button type="button" className="button secondary" disabled={busy}
            onClick={() => {setAdding(false); setPassword(''); setCode(''); setWord(false);}}>Отмена</button>
        </div>
      </form>}
    </section>
  </main>;
}
