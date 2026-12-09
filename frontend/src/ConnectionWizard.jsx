import React, {useState} from 'react';
import Progress from './Progress';

const providers = {
  yandex: {
    title: 'Яндекс', domains: ['yandex.ru', 'yandex.com', 'ya.ru'],
    imap: 'imap.yandex.ru', caldav: 'https://caldav.yandex.ru',
    imapHelp: 'Разрешите вход по IMAP и создайте пароль приложения для Почты.',
    caldavHelp: 'Создайте пароль приложения с типом «Календарь» в Яндекс ID.',
    imapDocs: 'https://yandex.ru/support/yandex-360/customers/mail/ru/mail-clients/others',
    caldavDocs: 'https://yandex.ru/support/yandex-360/customers/calendar/web/ru/data-exchange/synchronization/sync-desktop',
  },
  mail: {
    title: 'Mail.ru', domains: ['mail.ru', 'inbox.ru', 'list.ru', 'bk.ru', 'internet.ru'],
    imap: 'imap.mail.ru', caldav: 'https://calendar.mail.ru',
    imapHelp: 'Создайте пароль для внешнего приложения в настройках безопасности Почты Mail.',
    caldavHelp: 'Создайте пароль для внешнего приложения в настройках безопасности Почты Mail.',
    imapDocs: 'https://help.mail.ru/mail/login/mailer/',
    caldavDocs: 'https://help.mail.ru/calendar-help/synchronization/about/',
  },
  apple: {
    title: 'iCloud', domains: ['icloud.com', 'me.com', 'mac.com'],
    imap: 'imap.mail.me.com', caldav: 'https://caldav.icloud.com',
    imapHelp: 'Используйте пароль приложения Apple. Если сервер отклоняет вход, попробуйте полный адрес в поле логина.',
    caldavHelp: 'Используйте адрес аккаунта Apple и пароль приложения.',
    imapDocs: 'https://support.apple.com/en-us/102525',
    caldavDocs: 'https://support.apple.com/en-us/102654',
  },
  google: {
    title: 'Gmail', domains: ['gmail.com', 'googlemail.com'], imap: 'imap.gmail.com',
    imapHelp: 'Используйте пароль приложения Google, если эта возможность доступна в вашем аккаунте.',
    imapDocs: 'https://support.google.com/accounts/answer/185833',
  },
};

export default function ConnectionWizard({source, current, api, onCancel, onConnected, onPending}) {
  const mail = source === 'imap';
  const endpoint = mail ? 'host' : 'url';
  const [email, setEmail] = useState(current.username.includes('@') ? current.username : '');
  const [provider, setProvider] = useState('auto');
  const [details, setDetails] = useState(null);
  const [note, setNote] = useState(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');

  function setWorking(message) {
    setPending(message);
    onPending(message);
  }

  async function next(event) {
    event.preventDefault();
    if (pending) return;
    const address = email.trim();
    const at = address.lastIndexOf('@');
    const domain = address.slice(at + 1).toLowerCase();
    const providerId = provider === 'auto' ? Object.keys(providers).find(id => providers[id].domains.includes(domain)) : provider;
    const preset = providers[providerId];
    const defaults = mail ? {host: '', port: 993, security: 'tls'} : {url: ''};
    const username = mail && providerId === 'apple' ? address.slice(0, at) : address;
    let server = {};
    let suggestion = '';
    setError('');
    if (preset && !preset[source]) {
      setError('Google Календарь требует входа через OAuth. Для другого CalDAV-сервера выберите «Укажу сервер сам».');
      return;
    }
    if (preset) {
      server = {[endpoint]: preset[source]};
      suggestion = `Подставлены настройки ${preset.title}.`;
    } else if (provider === 'auto') {
      setWorking('Ищем настройки домена');
      try {
        server = await api(`/connections/setup/${source}/discover`, {method: 'POST', body: JSON.stringify({domain})});
        suggestion = server[endpoint] ? 'Настройки найдены в DNS вашего домена.' : 'Настройки в DNS не найдены. Укажите адрес сервера.';
      } catch (failure) {
        suggestion = failure.message + ' Попробуйте ещё раз или укажите сервер вручную.';
      } finally {
        setWorking('');
      }
    } else if (current.username === username) {
      server = mail ? {host: current.host, port: current.port, security: current.security} : {url: current.url};
    }
    setNote({suggestion, help: preset?.[source + 'Help'], docs: preset?.[source + 'Docs']});
    setDetails({...defaults, ...server, username, password: ''});
  }

  function edit(field, value) {
    setDetails(old => ({...old, [field]: value}));
    setError('');
  }

  async function connect(event) {
    event.preventDefault();
    if (pending) return;
    setError('');
    setWorking('Проверяем подключение');
    try {
      const {settings, calendar_count} = await api(`/connections/setup/${source}`, {method: 'POST', body: JSON.stringify(details)});
      const message = calendar_count === 0 ? 'Календарь подключён. Доступных календарей пока нет.'
        : mail ? 'Почта подключена. Доступ к папке проверен.' : 'Календарь подключён. Список календарей доступен.';
      onConnected(settings, message);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setWorking('');
    }
  }

  return <form className="panel source-form connection-wizard" onSubmit={details ? connect : next}>
    <fieldset disabled={!!pending}>
      <div className="source-form-heading"><h2>{mail ? 'Подключить почту' : 'Подключить календарь'}</h2>
        <button type="button" className="button secondary" onClick={onCancel}>Отмена</button></div>
      {details ? <>
        {note.suggestion && <p className="muted">{note.suggestion}</p>}
        <div className="source-fields">
          <label>{mail ? 'Сервер IMAP' : 'HTTPS-адрес CalDAV'}
            <input value={details[endpoint]} required type={mail ? 'text' : 'url'} spellCheck={false}
              placeholder={mail ? 'imap.example.org' : 'https://calendar.example.org/dav'}
              onChange={event => edit(endpoint, event.target.value)}/></label>
          <label>Логин<input value={details.username} required autoComplete="off"
            onChange={event => edit('username', event.target.value)}/></label>
          {mail && <>
            <label>Порт<input type="number" min="1" max="65535" required value={details.port}
              onChange={event => edit('port', event.target.value === '' ? '' : event.target.valueAsNumber)}/></label>
            <label>Защита соединения<select value={details.security} onChange={event => {
              const nextSecurity = event.target.value;
              setDetails(old => ({...old, security: nextSecurity, port: [993, 143].includes(old.port) ? (nextSecurity === 'tls' ? 993 : 143) : old.port}));
              setError('');
            }}><option value="tls">TLS</option><option value="starttls">STARTTLS</option></select></label>
          </>}
          <label>Пароль {note.docs ? 'приложения' : 'или пароль приложения'}
            <input type="password" required autoComplete="new-password" value={details.password}
              onChange={event => edit('password', event.target.value)}/></label>
        </div>
        {note.help && <p className="muted">{note.help} <a href={note.docs} target="_blank" rel="noreferrer">Инструкция сервиса ↗</a></p>}
        <div className="button-row source-actions">
          <button type="submit" className="button primary">Проверить и подключить</button>
          <button type="button" className="button secondary" onClick={() => {setDetails(null); setError('');}}>Назад</button>
        </div>
      </> : <>
        <div className="source-fields">
          <label>Адрес электронной почты<input type="email" autoComplete="email" required value={email}
            placeholder="name@example.org" onChange={event => {setEmail(event.target.value); setError('');}}/></label>
          <label>Провайдер<select value={provider} onChange={event => {setProvider(event.target.value); setError('');}}>
            <option value="auto">Определить автоматически</option>
            {Object.entries(providers).filter(([, preset]) => preset[source]).map(([id, preset]) =>
              <option key={id} value={id}>{preset.title}</option>)}
            <option value="manual">Укажу сервер сам</option>
          </select></label>
        </div>
        <div className="button-row source-actions"><button type="submit" className="button primary">Далее</button></div>
      </>}
    </fieldset>
    {pending && <div className="source-result" role="status"><p>{pending}…</p><Progress label={pending}/></div>}
    {error && <p className="source-result source-error" role="alert">{error}</p>}
  </form>;
}
