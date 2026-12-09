import React, {useEffect, useState} from 'react';
import {Mail, Send} from 'lucide-react';
import Progress from './Progress';

const json = (method, body = {}) => ({method, body: JSON.stringify(body)});

export default function EmailNotifications({api, admin, reportError, notify}) {
  const [prefs, setPrefs] = useState(null);
  const [smtp, setSmtp] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [address, setAddress] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState('');

  useEffect(() => {
    const request = new AbortController();
    async function load() {
      try {
        const [settings, relay] = await Promise.all([api('/notifications', {signal: request.signal}),
          admin ? api('/notifications/smtp', {signal: request.signal}) : null]);
        if (request.signal.aborted) return;
        setPrefs(settings);
        setAddress(settings.pending || settings.address);
        setSmtp(relay);
      } catch (error) {if (!request.signal.aborted) reportError(error);}
    }
    load();
    return () => request.abort();
  }, [api, admin]);

  async function run(label, action) {
    if (busy) return;
    setBusy(label);
    try {await action();} catch (error) {reportError(error);}
    finally {setBusy('');}
  }

  function change(field, value) {
    setDirty(true);
    setSmtp(previous => ({...previous, [field]: value,
      ...(field === 'security' && [465, 587].includes(previous.port) ? {port: value === 'tls' ? 465 : 587} : {})}));
  }

  return <div className="workspace-page notifications-page">
    <div className="page-heading"><div><h1>Почтовые уведомления</h1></div></div>
    {busy && <div className="panel" role="status">{busy}<Progress label={busy}/></div>}
    {smtp && <form className="panel source-form" onSubmit={event => {
      event.preventDefault();
      run('Сохраняем SMTP', async () => {
        const {password_present, ...draft} = smtp;
        const saved = await api('/notifications/smtp', json('PUT', draft));
        setSmtp(saved); setPrefs(previous => ({...previous, available: saved.enabled})); setDirty(false); notify('Настройки SMTP сохранены');
      });
    }}><fieldset disabled={!!busy}>
      <div className="source-form-heading"><div><h2>Почта платформы</h2><p className="muted">Общий сервер исходящих уведомлений для всех пользователей.</p></div>
        <label className="checkbox-label"><input type="checkbox" checked={smtp.enabled} onChange={event => change('enabled', event.target.checked)}/>Включить рассылку</label></div>
      <div className="source-fields">
        <label>SMTP-сервер<input value={smtp.host} placeholder="smtp.example.org" onChange={event => change('host', event.target.value)}/></label>
        <label>Адрес отправителя<input type="email" value={smtp.sender} placeholder="aiagent@example.org" onChange={event => change('sender', event.target.value)}/></label>
        <label>Защита соединения<select value={smtp.security} onChange={event => change('security', event.target.value)}><option value="tls">TLS</option><option value="starttls">STARTTLS</option></select></label>
        <label>Порт<input type="number" min="1" max="65535" required value={smtp.port} onChange={event => change('port', event.target.value === '' ? '' : event.target.valueAsNumber)}/></label>
        <label>Логин SMTP<input autoComplete="off" value={smtp.username} onChange={event => change('username', event.target.value)}/></label>
        <label>Пароль SMTP<input type="password" autoComplete="new-password" value={smtp.password || ''} placeholder={smtp.password_present ? 'Пароль сохранён' : undefined}
          onChange={event => change('password', event.target.value)}/></label>
      </div>
      <div className="button-row source-actions"><button className="button primary" disabled={!dirty}>Сохранить</button>
        <button type="button" className="button secondary" disabled={dirty || !smtp.host || !smtp.sender} onClick={() => run('Отправляем тестовое письмо', async () => {
          const result = await api('/notifications/smtp/test', json('POST')); notify('Тестовое письмо отправлено на ' + result.recipient);
        })}><Send size={16}/>Отправить тест отправителю</button></div>
    </fieldset></form>}
    {prefs && <section className="panel source-form">
      <div className="panel-heading"><Mail size={18}/><h2>Мои уведомления</h2></div>
      {!prefs.available && <p className="muted">Администратор пока не включил почтовую рассылку.</p>}
      {prefs.address && <p>Подтверждённый адрес · <strong>{prefs.address}</strong></p>}
      <form className="notification-address" onSubmit={event => {event.preventDefault(); run('Отправляем код', async () => {
        setPrefs(await api('/notifications/address', json('POST', {address}))); setCode(''); notify('Код отправлен');
      });}}>
        <label>Адрес для уведомлений<input required type="email" value={address} disabled={!!busy || !prefs.available} onChange={event => setAddress(event.target.value)} placeholder="name@example.org"/></label>
        <button className="button secondary" disabled={!!busy || !prefs.available || address === prefs.address}>Отправить код</button>
      </form>
      {prefs.pending && <form className="notification-address" onSubmit={event => {event.preventDefault(); run('Проверяем код', async () => {
        const current = await api('/notifications/address/verify', json('POST', {code})); setPrefs(current); setAddress(current.address); setCode(''); notify('Адрес подтверждён');
      });}}><label>Код из письма на {prefs.pending}<input required autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6}
        value={code} onChange={event => setCode(event.target.value)}/></label><button className="button primary" disabled={!!busy}>Подтвердить адрес</button></form>}
      <fieldset disabled={!!busy || !prefs.address}><legend>Получать письма</legend>
        {[['approvals', 'Агент ждёт моего подтверждения'], ['schedules', 'Задание по расписанию завершилось']].map(([key, title]) =>
          <label className="checkbox-label" key={key}><input type="checkbox" checked={prefs[key]} onChange={event => run('Сохраняем подписку', async () => {
            setPrefs(await api('/notifications', json('PUT', {approvals: prefs.approvals, schedules: prefs.schedules, [key]: event.target.checked})));
          })}/>{title}</label>)}
      </fieldset>
    </section>}
  </div>;
}
