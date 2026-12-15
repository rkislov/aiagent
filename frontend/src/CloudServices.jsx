import React, {useEffect, useRef, useState} from 'react';
import {Calendar, Cloud, Mail} from 'lucide-react';
import MailFolders from './MailFolders';

const groups = [
  {title: 'Google', items: [['gmail', 'Gmail', 'mail'], ['google_calendar', 'Google Календарь', 'google'], ['google_drive', 'Google Диск', 'google']]},
  {title: 'Яндекс', items: [['yandex_mail', 'Яндекс Почта', 'mail'], ['yandex_calendar', 'Яндекс Календарь', 'calendar'], ['yandex_disk', 'Яндекс Диск', 'cloud']]},
  {title: 'Mail.ru', items: [['mailru_mail', 'Почта Mail', 'mail'], ['mailru_calendar', 'Календарь Mail', 'calendar'], ['mailru_cloud', 'Облако Mail', 'cloud']]},
];
const docs = {
  gmail: 'https://support.google.com/accounts/answer/185833',
  yandex_mail: 'https://yandex.ru/support/yandex-360/customers/mail/ru/mail-clients/others',
  yandex_calendar: 'https://yandex.ru/support/yandex-360/customers/calendar/web/ru/data-exchange/synchronization/sync-desktop',
  yandex_disk: 'https://www.yandex.ru/support/yandex-360/customers/disk/web/ru/upload-and-download/webdav',
  mailru_mail: 'https://help.mail.ru/mail/login/mailer/',
  mailru_calendar: 'https://help.mail.ru/calendar-help/synchronization/about/',
  mailru_cloud: 'https://help.mail.ru/cloud/desktop/webdav/',
};
const endpoint = name => '/connections/settings/' + name;

export default function CloudServices({api, sources, onSaved, notify}) {
  const [picked, setPicked] = useState(null);
  const [draft, setDraft] = useState(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [result, setResult] = useState('');
  const processed = useRef(false);

  useEffect(() => {
    if (processed.current || new URLSearchParams(location.search).get('cloud') !== 'google') return;
    processed.current = true;
    const params = new URLSearchParams(location.hash.slice(1));
    history.replaceState(null, '', location.pathname);
    if (params.get('error')) {setError('Вход через Google отменён или отклонён.'); return;}
    if (!params.get('code') || !params.get('state')) return;
    setPending('Сохраняю подключение Google');
    api('/cloud-services/google/complete', {method: 'POST', body: JSON.stringify({code: params.get('code'), state: params.get('state')})})
      .then(async ({source, settings}) => {
        onSaved(source, settings);
        setPending('Проверяю подключение Google');
        await api(endpoint(source) + '/check', {method: 'POST', body: '{}'});
        setResult('Подключение Google работает.');
        notify('Сервис Google подключён');
      })
      .catch(failure => setError(failure.message))
      .finally(() => setPending(''));
  }, []);

  function choose(item) {
    const [name, , kind] = item;
    const source = sources[name];
    setPicked(item);
    setDraft(kind === 'google' ? {enabled: source.enabled, client_id: source.client_id, client_secret: '', refresh_token: ''} :
      {enabled: source.enabled || !source.password_present, username: source.username, password: '',
        ...(kind === 'mail' ? {folders: source.folders} : {})});
    setError(''); setResult('');
  }
  const change = (field, value) => setDraft(current => ({...current, [field]: value}));
  const previous = picked && sources[picked[0]];
  const google = picked?.[2] === 'google';
  const savedCredentials = google ? previous.refresh_token_present : previous?.password_present;
  const callback = location.origin + '/google-workspace/callback';

  async function save(authorize = false) {
    const [name, , kind] = picked;
    setError(''); setResult('');
    setPending(authorize ? 'Перехожу к входу Google' : 'Проверяю подключение');
    try {
      const {folders, ...fields} = draft;
      const values = {...fields, ...(folders === undefined ? {} : {folders: folders.filter(value => value.trim())})};
      if (name === 'gmail') values.password = values.password.replaceAll(' ', '');
      if (authorize && !(previous.refresh_token_present || values.refresh_token)) values.enabled = false;
      const saved = await api(endpoint(name), {method: 'PUT', body: JSON.stringify(values)});
      onSaved(name, saved);
      setDraft(current => ({...current, enabled: saved.enabled, ...(google ? {client_secret: '', refresh_token: ''} : {password: ''})}));
      if (authorize) {
        const {url} = await api('/cloud-services/google/' + name + '/authorize', {method: 'POST', body: '{}'});
        location.assign(url);
      } else {
        if (saved.enabled) {
          setResult('Настройки сохранены. Выполняется проверка.');
          await api(endpoint(name) + '/check', {method: 'POST', body: '{}'});
          setResult('Подключение работает.');
        } else setResult('Настройки сохранены. Подключение выключено.');
      }
    } catch (failure) {setError(failure.message);}
    finally {setPending('');}
  }

  return <section className="panel cloud-services">
    <h2>Почта, календари и файлы</h2>
    <div className="cloud-service-grid grid gap-3">
      {groups.map(group => <section key={group.title}><h3>{group.title}</h3>
        {group.items.map(item => {
          const [name, title, kind] = item;
          const Icon = kind === 'mail' ? Mail : kind === 'calendar' || name === 'google_calendar' ? Calendar : Cloud;
          return <button type="button" className="button secondary" aria-pressed={picked?.[0] === name} key={name}
            disabled={!!pending} onClick={() => choose(item)}><Icon size={16}/>{title}{sources[name]?.enabled && ' · включён'}</button>;
        })}</section>)}
    </div>
    {pending && <p role="status">{pending}…</p>}
    {result && <p role="status">{result}</p>}
    {error && <p role="alert" className="quick-action-error">{error}</p>}
    {picked && <form className="quick-action-editor" onSubmit={event => {event.preventDefault(); save();}}>
      <fieldset disabled={!!pending}>
        <h3>{picked[1]}</h3>
        {google ? <>
          <label>Client ID<input required value={draft.client_id} onChange={event => change('client_id', event.target.value)}/></label>
          <label>Client Secret<input type="password" autoComplete="new-password" value={draft.client_secret}
            placeholder={previous.client_secret_present ? 'Сохранён' : ''} onChange={event => change('client_secret', event.target.value)}/></label>
          <p className="muted text-sm">В OAuth-приложении Google укажите адрес возврата <code>{callback}</code>. Включите API выбранного сервиса. <a href="https://developers.google.com/identity/protocols/oauth2/web-server" target="_blank" rel="noreferrer">Инструкция Google ↗</a></p>
          <details><summary>У меня уже есть refresh token</summary>
            <label>Refresh token<input type="password" autoComplete="new-password" value={draft.refresh_token}
              placeholder={previous.refresh_token_present ? 'Сохранён' : ''} onChange={event => change('refresh_token', event.target.value)}/></label></details>
          <button type="button" className="button primary"
            disabled={!draft.client_id.trim() || !(draft.client_secret || previous.client_secret_present)} onClick={() => save(true)}>Войти через Google</button>
        </> : <>
          <label>Логин<input required autoComplete="username" value={draft.username} onChange={event => change('username', event.target.value)}/></label>
          <label>Пароль приложения<input type="password" autoComplete="new-password" value={draft.password}
            placeholder={savedCredentials ? 'Сохранён' : ''} onChange={event => change('password', event.target.value)}/></label>
          {picked[2] === 'mail' && <MailFolders key={picked[0]} api={api} source={picked[0]} saved={previous}
            draft={draft} onChange={folders => change('folders', folders)}/>}
          <p className="muted text-sm">Используйте пароль приложения для выбранного сервиса. <a href={docs[picked[0]]} target="_blank" rel="noreferrer">Инструкция ↗</a></p>
        </>}
        <label className="checkbox-label"><input type="checkbox" checked={draft.enabled}
          disabled={google && !(savedCredentials || draft.refresh_token)}
          onChange={event => change('enabled', event.target.checked)}/>Подключение включено</label>
        <button type="submit" className="button secondary">{draft.enabled ? 'Сохранить и проверить' : 'Сохранить'}</button>
      </fieldset>
    </form>}
  </section>;
}
