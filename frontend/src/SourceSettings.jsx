import React, {useState} from 'react';
import {BookOpen, Calendar, ClipboardList, Globe, Mail, Rss, Search, Server, Shield, Workflow} from 'lucide-react';
import MailFolders from './MailFolders';
import ConnectionWizard from './ConnectionWizard';
import Progress from './Progress';
import GarantChrome, {protectGarantLogin} from './GarantChrome';

const catalog = {
  imap: {title: 'Почта IMAP', group: 'communication', icon: Mail, capability: 'Чтение и поиск писем',
    fields: ['host', 'port', 'security', 'username', 'password']},
  caldav: {title: 'Календарь CalDAV', group: 'communication', icon: Calendar, capability: 'Чтение событий и встреч',
    fields: ['url', 'username', 'password'], advanced: ['calendars']},
  search: {title: 'Веб-поиск', group: 'communication', icon: Globe, capability: 'Поиск через SearXNG, Tavily или Brave',
    fields: ['engine', 'base_url', 'api_key']},
  rss: {title: 'RSS и Atom', group: 'communication', icon: Rss, capability: 'Чтение новостей из лент', fields: ['feeds']},
  jira: {title: 'Jira', group: 'work', icon: ClipboardList, capability: 'Чтение задач, запись с подтверждением',
    fields: ['url', 'edition', 'auth_mode', 'username', 'password']},
  confluence: {title: 'Confluence', group: 'work', icon: BookOpen, capability: 'Чтение страниц, публикация с подтверждением',
    fields: ['url', 'edition', 'auth_mode', 'username', 'password']},
  garant: {title: 'ГАРАНТ', group: 'work', icon: BookOpen, capability: 'Поиск нормативных актов и чтение фрагментов',
    fields: ['auth_mode', 'api_key']},
  redmine: {title: 'Redmine', group: 'work', icon: ClipboardList, capability: 'Чтение задач, запись с подтверждением',
    fields: ['url', 'auth_mode', 'username', 'password']},
  bitrix24: {title: 'Битрикс24', group: 'work', icon: Workflow, capability: 'Задачи и лиды CRM',
    fields: ['url', 'username', 'password', 'crm_enabled']},
  one_c: {title: '1С через OData', group: 'work', icon: ClipboardList, capability: 'Чтение разрешённых коллекций',
    fields: ['url', 'username', 'password', 'entities']},
  ssh: {title: 'SSH', group: 'infrastructure', icon: Server, capability: 'Разрешённые команды с подтверждением',
    fields: ['host', 'port', 'username', 'password', 'host_key_sha256', 'commands']},
  shodan: {title: 'Shodan', group: 'infrastructure', icon: Shield, capability: 'Проверка собственных публичных IP',
    fields: ['api_key'], advanced: ['inventory']},
};

const categories = [
  ['all', 'Все'], ['communication', 'Почта и веб'], ['work', 'Работа'], ['infrastructure', 'Инфраструктура'],
];
const engines = {searxng: 'SearXNG', tavily: 'Tavily', brave: 'Brave'};
const defaultSearchUrls = {searxng: '', tavily: 'https://api.tavily.com', brave: 'https://api.search.brave.com'};

const labels = {
  host: 'Сервер', url: 'Адрес сервиса', base_url: 'Адрес API', port: 'Порт',
  security: 'Защита соединения', username: 'Логин', password: 'Пароль или токен',
  api_key: 'API-ключ', engine: 'Поисковая система', edition: 'Версия сервиса',
  auth_mode: 'Способ входа', calendars: 'Разрешённые календари',
  entities: 'Разрешённые коллекции OData', host_key_sha256: 'Отпечаток ключа SSH',
  commands: 'Разрешённые команды', inventory: 'Свои публичные IP и ожидаемые порты',
  crm_enabled: 'Включить чтение лидов CRM',
};
const hints = {
  calendars: 'Одно имя или URL на строку. Пустое поле разрешает чтение всех доступных календарей.',
  entities: 'Одно точное имя коллекции на строку.',
  commands: 'Одна точная команда на строку.',
  inventory: 'До 10 IP, которыми вы управляете. Формат JSON, например {"192.0.2.10": [443]}.',
  host_key_sha256: 'Отпечаток сервера в формате SHA256:…',
};
const choices = {
  engine: engines,
  security: {tls: 'TLS', starttls: 'STARTTLS'},
  edition: {cloud: 'Cloud', server: 'Server / Data Center'},
};

function FeedFields({feeds, onChange}) {
  return <section className="source-feeds">
    <h3>Ленты</h3>
    {feeds.map((feed, index) => <div className="source-feed" key={index}>
      <label>Имя ленты {index + 1}
        <input required pattern="[a-z][a-z0-9_]{0,63}" value={feed.name} placeholder="news"
          onChange={event => onChange(feeds.map((item, row) => row === index ? {...item, name: event.target.value} : item))}/>
      </label>
      <label>URL ленты {index + 1}
        <input required type="url" value={feed.url} placeholder="https://example.org/feed.xml"
          onChange={event => onChange(feeds.map((item, row) => row === index ? {...item, url: event.target.value} : item))}/>
      </label>
      <button type="button" className="button secondary" onClick={() => onChange(feeds.filter((_, row) => row !== index))}
        aria-label={'Удалить ленту ' + (index + 1)}>Удалить</button>
    </div>)}
    <button type="button" className="button secondary" disabled={feeds.length >= 100}
      onClick={() => onChange([...feeds, {name: '', url: ''}])}>Добавить ленту</button>
  </section>;
}

function SourceField({source, name, entry, onChange}) {
  const value = entry[name];
  const secret = ['password', 'api_key'].includes(name);
  if (name === 'feeds') return <FeedFields feeds={value} onChange={onChange}/>;
  if (typeof value === 'boolean') return <label className="checkbox-label">
    <input type="checkbox" checked={value} onChange={event => onChange(event.target.checked)}/>{labels[name]}
  </label>;

  let label = labels[name];
  if (source === 'bitrix24') {
    label = ({url: 'Адрес портала', username: 'ID пользователя вебхука', password: 'Токен вебхука'})[name] || label;
  } else if (source === 'imap' && name === 'password') {
    label = 'Пароль для IMAP';
  } else if (name === 'password' && ['jira', 'confluence'].includes(source)) {
    label = entry.auth_mode === 'bearer' ? 'Персональный токен (PAT)' : entry.edition === 'cloud' ? 'API-токен Atlassian' : label;
  } else if (source === 'redmine' && entry.auth_mode === 'api_key' && name === 'password') {
    label = 'API-ключ Redmine';
  } else if (source === 'garant') {
    label = ({api_key: 'API-токен «Гарант Коннект»', username: 'Логин ГАРАНТа', password: 'Пароль ГАРАНТа'})[name] || label;
  }
  const options = name === 'auth_mode'
    ? (source === 'garant' ? {browser: 'Логин и пароль в Chrome', api: 'Гарант Коннект'}
      : source === 'redmine' ? {basic: 'Логин и пароль', api_key: 'API-ключ'}
      : {basic: 'Логин и пароль / API-токен', bearer: 'Персональный токен (PAT)'})
    : choices[name];
  const hideUsername = ['jira', 'confluence', 'redmine'].includes(source) && entry.auth_mode !== 'basic';
  if ((hideUsername && name === 'username') || (source === 'search' && entry.engine === 'searxng' && name === 'api_key')) return null;
  const list = ['calendars', 'entities', 'commands'].includes(name);
  return <label>{label}
    {options ? <select value={value} onChange={event => onChange(event.target.value)}>
      {Object.entries(options).map(([id, title]) => <option value={id} key={id}>{title}</option>)}
    </select> : (list || name === 'inventory') ? <textarea rows={3}
      value={list ? value.join('\n') : typeof value === 'string' ? value : JSON.stringify(value, null, 2)}
      onChange={event => onChange(list ? event.target.value.split('\n') : event.target.value)}/>
      : <input type={secret ? 'password' : name === 'port' ? 'number' : 'text'} value={value ?? ''}
        maxLength={source === 'garant' && name === 'username' ? 100 : source === 'garant' && name === 'password' ? 512 : undefined}
        min={name === 'port' ? 1 : undefined} max={name === 'port' ? 65535 : undefined}
        required={name === 'port'} autoComplete={secret ? 'new-password' : 'off'}
        placeholder={secret && entry[name + '_present'] ? 'Сохранён. Заполните, если хотите заменить' : undefined}
        onChange={event => onChange(name === 'port' ? (event.target.value === '' ? '' : event.target.valueAsNumber) : event.target.value)}/>}
    {hints[name] && <small className="source-hint">{hints[name]}</small>}
    {source === 'garant' && name === 'api_key' && <small className="source-hint">
      Токен выдаёт ваша обслуживающая организация ГАРАНТа.
    </small>}
  </label>;
}

export default function SourceSettings({active, sources, api, onSaved, refresh, reportError}) {
  const [selected, setSelected] = useState('imap');
  const [category, setCategory] = useState('all');
  const [query, setQuery] = useState('');
  const [drafts, setDrafts] = useState({});
  const [results, setResults] = useState({});
  const [pending, setPending] = useState('');
  const [wizard, setWizard] = useState('');
  const visible = Object.keys(catalog).filter(name => {
    const source = catalog[name];
    const searchText = [source.title, source.capability, name].join(' ').toLocaleLowerCase();
    return sources[name] && (category === 'all' || source.group === category) && searchText.includes(query.trim().toLocaleLowerCase());
  });
  const name = visible.includes(selected) ? selected : visible[0];
  const definition = catalog[name];
  const entry = drafts[name] || sources[name];
  const result = results[name];
  const changed = Boolean(drafts[name]);
  const garantBrowser = name === 'garant' && entry.auth_mode === 'browser';
  const checkable = !['ssh', 'shodan'].includes(name) && !garantBrowser;
  const wizardOpen = wizard === name;

  function applySaved(updated) {
    onSaved(name, updated);
    setDrafts(current => Object.fromEntries(Object.entries(current).filter(([id]) => id !== name)));
    return refresh().catch(reportError);
  }

  function change(field, value) {
    setDrafts(current => {
      const currentEntry = current[name] || sources[name];
      const next = {...currentEntry, [field]: value};
      if (field === 'engine' && currentEntry.base_url === defaultSearchUrls[currentEntry.engine]) {
        next.base_url = defaultSearchUrls[value];
      }
      return {...current, [name]: next};
    });
    setResults(current => ({...current, [name]: null}));
  }

  async function submit(event) {
    event.preventDefault();
    if (pending) return;
    const check = event.nativeEvent.submitter?.value === 'check';
    let phase = changed ? 'Сохранение' : 'Проверка';
    setPending(phase);
    setResults(current => ({...current, [name]: null}));
    try {
      if (changed) {
        const payload = {...entry};
        if (name === 'garant') {
          const username = payload.username?.trim() || '';
          const password = payload.password || '';
          delete payload.username;
          delete payload.password;
          if (garantBrowser && (username || password)) {
            if (!username || !password) throw new Error('Укажите логин и пароль ГАРАНТа.');
            payload.browser_login = await protectGarantLogin(username, password);
          }
        }
        for (const field of ['folders', 'calendars', 'entities', 'commands']) {
          if (payload[field]) payload[field] = payload[field].filter(line => line.trim());
        }
        if (typeof payload.inventory === 'string') {
          try { payload.inventory = JSON.parse(payload.inventory); }
          catch { throw new Error('В списке IP и портов исправьте JSON.'); }
        }
        const updated = await api('/connections/settings/' + name, {method: 'PUT', body: JSON.stringify(payload)});
        await applySaved(updated);
      }
      if (check) {
        phase = 'Проверка';
        setPending(phase);
        const tested = await api('/connections/settings/' + name + '/check', {method: 'POST', body: '{}'});
        const message = tested.sample_count === 0 ? 'Проверка прошла успешно. В выборке нет записей.'
          : 'Проверка прошла успешно.';
        setResults(current => ({...current, [name]: {message}}));
      } else {
        setResults(current => ({...current, [name]: {message: 'Настройки источника сохранены.'}}));
      }
    } catch (error) {
      setResults(current => ({...current, [name]: {error: true, message: phase + ' · ' + error.message}}));
    } finally {
      setPending('');
    }
  }

  return <section className="source-settings" aria-label="Источники данных">
    <div className="source-filters">
      <label className="source-search"><Search size={17}/><input aria-label="Поиск источника" placeholder="Поиск источника"
        value={query} disabled={!!pending} onChange={event => setQuery(event.target.value)}/></label>
      <div className="source-categories" aria-label="Группы источников">
        {categories.map(([id, title]) => <button type="button" key={id} aria-pressed={category === id}
          disabled={!!pending} onClick={() => setCategory(id)}>{title}</button>)}
      </div>
    </div>
    {!definition ? <p className="panel">Источники не найдены.</p> : <div className="source-layout">
      <div className="source-catalog" aria-label="Список источников">
        {visible.map(id => {
          const {icon: Icon, title} = catalog[id];
          return <button type="button" key={id} aria-pressed={id === name} disabled={!!pending} onClick={() => setSelected(id)}>
            <Icon size={18}/><span><strong>{title}</strong><small>{drafts[id] ? 'Не сохранено' : sources[id].enabled ? 'Включено' : 'Выключено'}</small></span>
          </button>;
        })}
      </div>
      {wizardOpen ? <ConnectionWizard key={name} source={name} current={sources[name]} api={api} onPending={setPending}
        onCancel={() => setWizard('')} onConnected={(updated, message) => {
          applySaved(updated);
          setWizard('');
          setResults(current => ({...current, [name]: {message}}));
        }}/>
      : <form className="panel source-form" onSubmit={submit} key={name}>
        <fieldset disabled={!!pending}>
          <div className="source-form-heading">
            <div><h2>{definition.title}</h2><p className="muted">{definition.capability}</p></div>
            <div className="source-heading-actions">
              {['imap', 'caldav'].includes(name) && <button type="button" className="button secondary"
                onClick={() => setWizard(name)}>Мастер подключения</button>}
              <label className="checkbox-label"><input type="checkbox" checked={entry.enabled}
                onChange={event => change('enabled', event.target.checked)}/>Включено</label>
            </div>
          </div>
          {sourceFields(garantBrowser ? ['auth_mode', 'username', 'password'] : definition.fields)}
          {active && name === 'imap' && <MailFolders api={api} source={name} saved={sources[name]} draft={entry}
            onChange={folders => change('folders', folders)}/>}
          {garantBrowser && <>
            <p className="muted">{entry.browser_login_present && entry.browser_login !== null
              ? 'Данные входа сохранены. Заполните оба поля, чтобы заменить их.'
              : 'Сохраните данные, чтобы aiagent входил в ГАРАНТ в этом профиле Chrome.'}</p>
            <div className="button-row source-actions">
              <a className="button secondary" href="/static/aiagent-chrome-kad.zip" download>Скачать расширение Chrome 0.1.7</a>
              {entry.browser_login_present && entry.browser_login !== null && <button className="button secondary" type="button"
                onClick={() => change('browser_login', null)}>Удалить данные входа</button>}
            </div>
            {entry.enabled && !changed && <GarantChrome api={api} label="Проверить подключение в Chrome"
              request={{action: 'search', query: 'Гражданский кодекс Российской Федерации', limit: 1}}
              onResult={() => {}}/>}
          </>}
          {definition.advanced && <details className="source-advanced">
            <summary>Дополнительные параметры</summary>
            {sourceFields(definition.advanced)}
          </details>}
          {name === 'bitrix24' && <p className="muted">Укажите адрес портала без пути /rest.</p>}
          {name === 'ssh' && <p className="muted">Для проверки SSH запустите разрешённую команду через агента и подтвердите её.</p>}
          {name === 'shodan' && <p className="muted">Для проверки инвентаря запросите её у агента и подтвердите отправку IP в Shodan.</p>}
          <div className="button-row source-actions">
            <button type="submit" className="button primary" disabled={!changed}>Сохранить</button>
            {checkable && <button type="submit" value="check" className="button secondary" disabled={!entry.enabled}>
              {changed ? 'Сохранить и проверить' : 'Проверить подключение'}
            </button>}
          </div>
        </fieldset>
        {pending && <div className="source-result" role="status"><p>{pending}…</p><Progress label={pending}/></div>}
        {result && <p role={result.error ? 'alert' : 'status'} className={'source-result' + (result.error ? ' source-error' : '')}>{result.message}</p>}
      </form>}
    </div>}
  </section>;

  function sourceFields(fields) {
    return <div className="source-fields">{fields.map(field => <SourceField key={field}
      source={name} name={field} entry={entry} onChange={value => change(field, value)}/>)}</div>;
  }
}
