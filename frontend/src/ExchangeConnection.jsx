import React, {useEffect, useRef, useState} from 'react';
import {CheckCircle2, Cloud, Server, TriangleAlert} from 'lucide-react';

const online = 'exchange_online';
const server = 'exchange_server';
const endpoint = '/connections/settings/';
const checks = [['inbox', 'Почта'], ['calendar', 'Календарь'], ['contacts', 'Контакты']];
const authMethods = {auto: 'Автоматически', ntlm: 'NTLM', basic: 'Basic по HTTPS'};

function makeDraft(source, settings) {
  const {enabled, tenant_id, client_id, url, username, auth_mode} = settings;
  return source === online ? {enabled, tenant_id, client_id, client_secret: '', allow_writes: !!settings.allow_writes}
    : {enabled, url, username, auth_mode: auth_mode || 'auto', password: ''};
}

function AccessChecks({result}) {
  const {inbox, calendar, contacts} = result.checks;
  const commonError = inbox.error && inbox.error === calendar.error && inbox.error === contacts.error;
  if (commonError) return <p role="alert" className="quick-action-error">
    Почта, календарь и контакты недоступны. {inbox.error}
  </p>;
  return <ul aria-label="Проверка доступа" className="grid gap-2 mt-4">
    {checks.map(([name, label]) => {
      const entry = result.checks[name];
      const Icon = entry.ok ? CheckCircle2 : TriangleAlert;
      return <li key={name} className="flex items-start gap-2"><Icon size={16} aria-hidden="true"/>
        <span><strong>{label}</strong> · {entry.ok ? 'доступ есть' : entry.error}</span></li>;
    })}
  </ul>;
}

export default function ExchangeConnection({api, sources, onSaved, initialSource}) {
  const [picked, setPicked] = useState(() => initialSource || (sources[server].enabled &&
    !sources[online].enabled && new URLSearchParams(location.search).get('cloud') !== 'exchange' ? server : online));
  const [draft, setDraft] = useState(() => makeDraft(picked, sources[picked]));
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [result, setResult] = useState(null);
  const processed = useRef(false);

  async function check(source) {
    setPending('Проверяю почту, календарь и контакты…');
    setResult(await api('/exchange/' + source + '/check', {method: 'POST', body: '{}'}));
  }

  useEffect(() => {
    if (processed.current || new URLSearchParams(location.search).get('cloud') !== 'exchange') return;
    processed.current = true;
    const params = new URLSearchParams(location.hash.slice(1));
    history.replaceState(null, '', location.pathname);
    if (params.get('error')) {
      setError('Вход через Microsoft отменён или отклонён. Проверьте согласие на доступ в Microsoft Entra.');
      return;
    }
    const code = params.get('code'), state = params.get('state');
    if (!code || !state) return;
    setPending('Завершаю подключение Microsoft 365…');
    api('/exchange/complete', {method: 'POST', body: JSON.stringify({code, state})})
      .then(async settings => {
        onSaved(online, settings);
        setDraft(makeDraft(online, settings));
        setNotice('Учётная запись Microsoft подключена.');
        await check(online);
      })
      .catch(failure => setError(failure.message))
      .finally(() => setPending(''));
  }, []);

  const previous = sources[picked];
  const isOnline = picked === online;
  const clientChanged = isOnline && draft.client_id.trim() !== previous.client_id;
  const applicationChanged = isOnline && (clientChanged || draft.tenant_id.trim() !== previous.tenant_id);
  const permissionsChanged = isOnline && previous.refresh_token_present && !!previous.allow_writes !== draft.allow_writes;
  const connected = isOnline && previous.refresh_token_present && !applicationChanged && !permissionsChanged;
  const enabled = isOnline ? connected && draft.enabled : draft.enabled;

  function clearStatus() {
    setError(''); setNotice(''); setResult(null);
  }

  function change(field, value) {
    clearStatus();
    setDraft(current => ({...current, [field]: value}));
  }

  function choose(source) {
    setPicked(source);
    setDraft(makeDraft(source, sources[source]));
    clearStatus();
  }

  async function save(authorize = false) {
    clearStatus();
    setPending('Сохраняю подключение…');
    try {
      const fields = isOnline
        ? {...draft, enabled, client_id: draft.client_id.trim(), tenant_id: draft.tenant_id.trim()}
        : {...draft, url: draft.url.trim(), username: draft.username.trim()};
      const saved = await api(endpoint + picked, {method: 'PUT', body: JSON.stringify(fields)});
      onSaved(picked, saved);
      setDraft(makeDraft(picked, saved));
      if (authorize) {
        const {url} = await api('/exchange/authorize', {method: 'POST', body: '{}'});
        location.assign(url);
      } else {
        setNotice(saved.enabled ? 'Настройки сохранены.' : 'Настройки сохранены. Подключение выключено.');
        if (saved.enabled) await check(picked);
      }
    } catch (failure) {setError(failure.message);}
    finally {setPending('');}
  }

  return <section className="panel cloud-services">
    <h2>Microsoft Exchange</h2>
    <p className="muted">Читайте письма, просматривайте календари и находите контакты в чате.</p>
    <div className="button-row" aria-label="Тип сервера Exchange">
      {[[online, 'Microsoft 365', Cloud], [server, 'Exchange Server', Server]].map(([source, label, Icon]) =>
        <button type="button" className={'button ' + (picked === source ? 'primary' : 'secondary')} key={source}
          aria-pressed={picked === source} disabled={!!pending} onClick={() => choose(source)}>
          <Icon size={16}/>{label}{sources[source].enabled && ' · включён'}
        </button>)}
    </div>
    <form className="quick-action-editor" onSubmit={event => {event.preventDefault(); if (!permissionsChanged) save();}}>
      <fieldset disabled={!!pending}>
        {isOnline ? <>
          <label>Tenant ID<input value={draft.tenant_id} placeholder="organizations"
            onChange={event => change('tenant_id', event.target.value)}/></label>
          <label>Client ID<input value={draft.client_id} placeholder="Application (client) ID"
            onChange={event => change('client_id', event.target.value)}/></label>
          <label>Client Secret<input type="password" autoComplete="new-password" value={draft.client_secret}
            placeholder={previous.client_secret_present && !clientChanged ? 'Сохранён' : 'Значение секрета'}
            onChange={event => change('client_secret', event.target.value)}/></label>
          <label className="checkbox-label"><input type="checkbox" checked={draft.allow_writes}
            onChange={event => change('allow_writes', event.target.checked)}/>Создавать черновики писем и события календаря</label>
          {permissionsChanged && <p role="status" className="muted text-sm">
            Чтобы изменить права, войдите в Microsoft заново. До завершения входа подключение будет отключено.
          </p>}
          <details>
            <summary>Как настроить приложение в Microsoft Entra</summary>
            <p className="muted">Зарегистрируйте приложение типа <strong>Web</strong>. Добавьте адрес возврата{' '}
              <code className="break-all">{location.origin}/exchange/callback</code> и делегированные разрешения{' '}
              <code>{draft.allow_writes ? 'Mail.ReadWrite' : 'Mail.Read'}</code>,{' '}
              <code>{draft.allow_writes ? 'Calendars.ReadWrite' : 'Calendars.Read'}</code> и <code>Contacts.Read</code>.
              {draft.allow_writes && <> Они дают доступ к изменению почты и календаря. Для контактов достаточно чтения.
                Право <code>Mail.Send</code> не требуется.</>} Для приложения одной
              организации введите её Directory (tenant) ID. Если организация требует согласия администратора,
              запросите его в Entra.{' '}
              <a href="https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app"
                target="_blank" rel="noreferrer">Инструкция Microsoft ↗</a></p>
          </details>
        </> : <>
          <label>Адрес Exchange<input required={enabled} value={draft.url} placeholder="https://exchange.example.com"
            onChange={event => change('url', event.target.value)}/></label>
          <label>Способ входа<select value={draft.auth_mode} onChange={event => change('auth_mode', event.target.value)}
            aria-describedby={draft.auth_mode === 'auto' ? 'exchange-auth-hint' : undefined}>
            {Object.entries(authMethods).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select></label>
          {draft.auth_mode === 'auto' && <p id="exchange-auth-hint" className="muted text-sm">
            Приоритет у NTLM. Если сервер не предлагает NTLM или Negotiate, aiagent проверит доступность Basic по HTTPS.
          </p>}
          <label>Логин<input required={enabled} value={draft.username} autoComplete="username"
            placeholder="DOMAIN\user или user@example.com" onChange={event => change('username', event.target.value)}/></label>
          <label>Пароль<input required={enabled && !previous.password_present} type="password" autoComplete="new-password"
            value={draft.password} placeholder={previous.password_present ? 'Сохранён' : ''}
            onChange={event => change('password', event.target.value)}/></label>
          <p className="muted text-sm">aiagent добавит путь <code>/EWS/Exchange.asmx</code>. Сервер должен быть доступен по HTTPS с доверенным сертификатом.</p>
        </>}
        <p className="muted text-sm">
          В чате вы один раз выбираете разрешённые действия Exchange на время задания.
          {(!isOnline || draft.allow_writes) && <> Агент может сохранять черновики и добавлять события.
            Письма и приглашения не отправляются.</>}
        </p>
        <label className="checkbox-label"><input type="checkbox" checked={enabled} disabled={isOnline && !connected}
          onChange={event => change('enabled', event.target.checked)}/>Подключение включено</label>
        <div className="button-row">
          {isOnline && <button type="button" className="button primary"
            disabled={!draft.client_id.trim() || !draft.tenant_id.trim() ||
              !(draft.client_secret || (!clientChanged && previous.client_secret_present))}
            onClick={() => save(true)}>{permissionsChanged ? 'Изменить права и войти в Microsoft' : connected ? 'Войти заново через Microsoft' : 'Войти через Microsoft'}</button>}
          {!permissionsChanged && <button type="submit" className={'button ' + (isOnline ? 'secondary' : 'primary')}>
            {enabled ? 'Сохранить и проверить' : 'Сохранить'}</button>}
        </div>
      </fieldset>
    </form>
    {pending && <p role="status">{pending}</p>}
    {notice && <p role="status">{notice}
      {!isOnline && authMethods[result?.auth_mode] && <> Проверка через <strong>{authMethods[result.auth_mode]}</strong>.</>}
    </p>}
    {error && <p role="alert" className="quick-action-error">{error}</p>}
    {result && <><p className="muted text-sm">Проверка доступа к чтению</p><AccessChecks result={result}/></>}
  </section>;
}
