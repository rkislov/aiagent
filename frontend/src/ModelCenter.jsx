import NerStudio from './NerStudio';
import React, {useEffect, useState} from 'react';
import {Activity, Check, ChevronDown, CircleAlert, Coins, Cpu, Database,
  KeyRound, Plug, Radio, RefreshCw, Search, ShieldCheck, Trash2, TriangleAlert, Wallet} from 'lucide-react';
import Progress from './Progress';
import {allowedModels, modeLabels, modelHealth, overview, parseDollars} from './model-center.js';

const tabs = [['overview', 'Обзор', Activity], ['policies', 'Политики', KeyRound], ['cost', 'Расходы', Wallet], ['ner', 'Обезличивание', ShieldCheck]];
const health = {healthy:'Без ошибок', warning:'Есть ошибки', paused:'На паузе', manual:'Вручную', idle:'Нет вызовов'};
const scopes = {all:'Все пользователи', group:'Группа', user:'Пользователь', project:'Проект'};
const count = n => n.toLocaleString('ru-RU');
const money = n => n == null ? '—' : '$' + n.toLocaleString('ru-RU', {maximumFractionDigits:6});
const summaryCost = n => n >= 1 ? '$' + n.toLocaleString('ru-RU', {maximumFractionDigits:2}) : money(n);
const delay = ms => ms == null ? '—' : ms >= 1000 ? count(Math.round(ms / 10) / 100) + ' с' : count(Math.round(ms)) + ' мс';
const date = value => new Date(value).toLocaleString('ru-RU', {day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'});
const matches = (value, query) => value.toLowerCase().includes(query.trim().toLowerCase());
const options = (method, body) => ({method, body:JSON.stringify(body)});

function useSnapshot(api, path, revision) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setError('');
    setPending(true);
    api(path, {signal, cache:'no-store'}).then(result => {
      if (!signal.aborted) setData(result);
    }).catch(e => {
      if (!signal.aborted) setError(e.message);
    }).finally(() => {
      if (!signal.aborted) setPending(false);
    });
    return () => controller.abort();
  }, [api, path, revision]);
  return {data, error, pending};
}

function Find({query, onChange, label}) {
  return <div className="mc-search">
    <Search size={16} aria-hidden="true"/>
    <input type="search" value={query} onChange={event => onChange(event.target.value)} aria-label={label} placeholder={label}/>
  </div>;
}

const measurements = [
  ['attempts', 'Вызовы', Radio, count],
  ['errors', 'Ошибки', CircleAlert, count],
  ['total_tokens', 'Токены', Database, count, 'usage_samples'],
  ['cost_usd', 'Стоимость', Coins, summaryCost, 'cost_samples'],
];

function Trend({history, field, label, format, samples}) {
  if (!history.length) return null;
  const max = Math.max(...history.map(day => day[field])) || 1;
  const width = 168 / history.length;
  const points = history.map((day, i) => day[field] == null || (samples && !day[samples] && day.attempts)
    ? null : [width * (i + .5), 36 - day[field] / max * 31]);
  const titles = history.map((day, i) => {
    const value = points[i] ? format(day[field]) : 'нет данных';
    return day.day.slice(5).split('-').reverse().join('.') + ' · ' + value;
  });
  return <svg className="mc-trend" role="img" aria-label={label + ' по дням. ' + titles.join(', ')} viewBox="0 0 168 40" preserveAspectRatio="none">
    {points.map((point, i) => <g key={history[i].day}>
      {point && points[i-1] && <>
        <polygon points={[points[i-1][0] + ',39',points[i-1],point,point[0] + ',39'].join(' ')} fill="currentColor" opacity=".09"/>
        <line x1={points[i-1][0]} y1={points[i-1][1]} x2={point[0]} y2={point[1]} stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke"/>
      </>}
      {point && <circle cx={point[0]} cy={point[1]} r={i === points.length - 1 ? 3 : 1.8} fill="currentColor"/>}
      <rect x={i * width} width={width} height="40" fill="transparent"><title>{titles[i]}</title></rect>
    </g>)}
  </svg>;
}

function Summary({models}) {
  const total = overview(models);
  return <div className="mc-metrics">
    {measurements.map(([key, label, Icon, format, samples]) => {
      const partial = samples && total[samples] < total.attempts;
      return <article className={'mc-card mc-metric mc-' + key} key={key}>
        <div className="mc-line"><Icon size={16}/>{label}</div>
        <strong>{partial && !total[samples] ? '—' : format(total[key])}</strong>
        <Trend history={total.history} field={key} label={label} format={format} samples={samples}/>
        {partial && <small>Данные по {count(total[samples])} из {count(total.attempts)} вызовов</small>}
      </article>;
    })}
  </div>;
}

function Trust({model}) {
  return model.trusted
    ? <span className="mc-line mc-trust"><ShieldCheck size={14}/>{model.local ? 'Локальная' : 'Доверенная'}</span>
    : <span className="mc-muted">Без доверия</span>;
}

function ModelRow({model, status, execute, busy}) {
  const [result, setResult] = useState(null);
  const [action, setAction] = useState('');
  async function run(kind) {
    setAction(kind);
    setResult(null);
    try {
      const answer = await execute('/model-center/' + kind, options('POST', {model:model.model}));
      setResult({ok:answer.ok, label:kind === 'reset' ? 'Пауза снята' :
        (answer.ok ? 'Модель ответила' : answer.error || 'Модель не ответила') + ' · ' + delay(answer.ms)});
    } catch (e) {
      setResult({ok:false, label:e.message});
    } finally {setAction('');}
  }
  const [expanded, setExpanded] = useState(false);
  const metrics = [
    ['Среднее время', 'avg_ms', delay], ['95-й процентиль', 'p95_ms', delay],
    ['Токены', 'total_tokens', count], ['Стоимость', 'cost_usd', money],
  ];
  return <details className="mc-model" onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary className="mc-grid">
      <span className="mc-name"><strong>{model.model.slice(model.provider.length + 1)}</strong><small>{model.provider}</small></span>
      <span className={'mc-health mc-' + status}>{health[status]}</span>
      <Trust model={model}/>
      <span data-label="Среднее">{delay(model.avg_ms)}</span>
      <span data-label="Вызовы">{count(model.attempts)}</span>
      <span data-label="Ошибки">{count(model.errors)}</span>
      <span data-label="Вход / выход, 1 млн">{money(model.input_usd)} / {money(model.output_usd)}</span>
      <ChevronDown size={16} className="mc-arrow"/>
    </summary>
    <div className="mc-detail">
      <div className="mc-stats">
        {metrics.map(([label, key, format]) => <div key={key} className={'mc-' + key}>
          <small>{label}</small><strong>{model[key] == null ? '—' : format(model[key])}</strong>
          {expanded && model[key]!=null && <Trend history={model.history} field={key} label={label} format={format}/>}
        </div>)}
      </div>
      {(model.usage_samples < model.attempts || model.cost_samples < model.attempts) &&
        <small>По части вызовов нет сведений о токенах или стоимости.</small>}
      <div className="mc-line mc-wrap">
        <span>{status === 'paused' ? 'Пауза автовыбора' : model.enabled ? 'В автовыборе' : 'Только ручной выбор'}</span>
        {model.reasoning && <span>Рассуждения</span>}{model.vision && <span>Изображения</span>}
        {model.last_attempt_at && <span>Последний вызов {date(model.last_attempt_at)}</span>}
      </div>
      {model.last_error && <div className="mc-line mc-caution"><TriangleAlert size={15}/>
        Последняя ошибка{model.last_error_at && ' ' + date(model.last_error_at)} · {model.last_error}</div>}
      {status === 'paused' && <div className="studio-row">
        <span>Автовыбор приостановлен до {date(model.paused_until)}.</span>
        <button type="button" className="button secondary" onClick={() => run('reset')} disabled={busy}>Снять паузу</button>
      </div>}
      <div className="mc-line mc-wrap">
        <button type="button" className="button secondary" disabled={busy} onClick={() => run('test')}>
          <Activity size={15}/>{action === 'test' ? 'Проверяю…' : 'Проверить модель'}
        </button>
        <small>Короткий запрос без пользовательских данных. Возможна плата за токены.</small>
      </div>
      {result && <p role={result.ok ? 'status' : 'alert'}>{result.label}</p>}
    </div>
  </details>;
}

function Overview({models, busy, execute}) {
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [trust, setTrust] = useState('');
  const rows = models.filter(m => matches(m.model, query) && (!status || modelHealth(m) === status) &&
    (!trust || (trust === 'trusted' ? m.trusted : trust === 'local' ? m.local && m.trusted : !m.trusted)));
  return <>
    <div className="studio-row"><h2>За последние 7 дней</h2><small><span className="mc-desktop">По выбранным моделям · </span>UTC</small></div>
    <Summary models={rows}/>
    <div className="mc-filters">
      <Find label="Поиск по модели или провайдеру" query={query} onChange={setQuery}/>
      <select aria-label="Состояние модели" value={status} onChange={event => setStatus(event.target.value)}>
        <option value="">Все состояния</option>
        {Object.entries(health).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <select aria-label="Доверие к модели" value={trust} onChange={event => setTrust(event.target.value)}>
        <option value="">Все модели</option><option value="trusted">Доверенные</option>
        <option value="local">Локальные доверенные</option><option value="external">Без доверия</option>
      </select>
    </div>
    <div className="mc-card">
      <div className="mc-grid mc-head" aria-hidden="true">
        <span>Модель · {rows.length}</span><span>Состояние</span><span>Доверие</span><span>Среднее</span>
        <span>Вызовы</span><span>Ошибки</span><span title="Цена входящих и исходящих токенов в USD за миллион">Вход / выход за 1 млн</span>
      </div>
      {rows.map(model => <ModelRow key={model.model} model={model} status={modelHealth(model)} busy={busy} execute={execute}/>)}
      {!rows.length && <p className="mc-empty">{models.length ? 'Модели не найдены. Измените фильтры.' : 'Добавьте модель в «Подключениях».'}</p>}
    </div>
  </>;
}


function recipients(data, scope) {
  return scope === 'all' ? [{id:'all', name:scopes.all}] : data[scope + 's'];
}

function policyName(data, {scope, target}) {
  const match = recipients(data, scope).find(item => item.id === target);
  return match?.username || match?.name || 'Недоступно';
}

function PolicyEditor({data, scope, target, saved, save, busy}) {
  const [mode, setMode] = useState(saved?.mode || 'normal');
  const [models, setModels] = useState(saved?.models ?? null);
  const [query, setQuery] = useState('');
  const [deleting, setDeleting] = useState(false);
  const draft = {scope, target, mode, models};
  const global = data.policies.find(rule => rule.scope === 'all');
  const rules = scope !== 'all' && global ? [global, draft] : [draft];
  if (scope === 'user') {
    const groups = data.groups.filter(g => g.members?.includes(target));
    rules.push(...data.policies.filter(rule => rule.scope === 'group' && groups.some(g => g.id === rule.target)));
  }
  const allowed = allowedModels(data.models, rules);
  const limited = models !== null;
  const local = rules.some(rule => rule.mode === 'local');
  const masked = !local && rules.some(rule => rule.mode === 'masked');
  const shown = data.models.filter(row => matches(row.model, query));
  const missing = (models || []).filter(id => !data.models.some(row => row.model === id));
  function toggle(id) {
    setModels(list => list.includes(id) ? list.filter(item => item !== id) : [...list, id]);
  }
  return <form className="mc-form" onSubmit={event => {
    event.preventDefault();
    if (!busy && !deleting && (!limited || models.length)) save('PUT', draft);
  }}>
    <label>Режим обработки
      <select value={mode} disabled={busy || deleting} onChange={event => setMode(event.target.value)}>
        {Object.entries(modeLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </label>
    <small>{mode === 'local' ? 'Изолированный чат. Запрос обрабатывает доверенная модель на этом сервере без внешнего обезличивания.'
      : mode === 'masked' ? 'Приватный чат. После обезличивания запрос получает только доверенная модель.'
      : 'Пользователь выбирает режим чата в пределах остальных правил.'}</small>
    <label className="mc-check"><input type="checkbox" checked={limited} disabled={busy || deleting}
      onChange={event => setModels(event.target.checked ? [] : null)}/>Разрешить только выбранные модели</label>
    {limited && <>
      <Find label="Поиск по списку моделей" query={query} onChange={setQuery}/>
      <div className="mc-choices">
        {shown.map(row => <label className="mc-check" key={row.model}>
          <input type="checkbox" checked={models.includes(row.model)} disabled={busy || deleting} onChange={() => toggle(row.model)}/>
          <span>{row.model}</span><Trust model={row}/>
        </label>)}
        {missing.map(id => <label className="mc-check" key={id}>
          <input type="checkbox" checked disabled={busy || deleting} onChange={() => toggle(id)}/>{id} · недоступна
        </label>)}
        {!shown.length && !missing.length && <small>Нет подходящих моделей.</small>}
      </div>
      <small>Выбрано {models.length}. {models.length === 0 && 'Отметьте хотя бы одну модель.'}</small>
    </>}
    {(!limited || models.length > 0) && (!allowed.length ? <p className="mc-line mc-caution">
      <TriangleAlert size={16}/>{local && !data.models.some(m => m.local && m.trusted && m.enabled)
        ? 'В автовыборе нет доверенных локальных моделей. Запросы по этому правилу будут заблокированы.'
        : 'Нет доступных моделей. При сохранении правила запросы будут заблокированы.'}
    </p> : <small>Подходят {allowed.length} из {data.models.length}
      {rules.length > 1 && ' · учтены ограничения ' + rules.filter(r=>r!==draft).map(r=>policyName(data,r)).join(', ')}</small>)}
    {masked && (data.redactor?.conflict ? <p className="mc-line mc-caution">Выбрано несколько моделей обезличивания. Оставьте одну.</p>
      : data.redactor?.browser ? <p className="mc-line mc-caution">Для обязательной проверки подключите серверную модель обезличивания. Сейчас доступна только модель в браузере.</p>
      : data.redactor ? <small>Повторная проверка · {data.redactor.model} · {data.redactor.local ? 'на сервере' : 'внешнее подключение'}. Возможна плата за токены.</small>
      : <p className="mc-line mc-caution"><TriangleAlert size={16}/>Модель обезличивания не подключена. Настройте её в «Подключениях».</p>)}
    {deleting ? <>
      <p>Удалить правило для «{policyName(data, draft)}»? Остальные ограничения сохранятся.</p>
      <div className="mc-line mc-wrap">
        <button type="button" className="button secondary mc-remove" disabled={busy}
          onClick={() => save('DELETE', {scope, target})}>Подтвердить удаление</button>
        <button type="button" className="studio-link" disabled={busy} onClick={() => setDeleting(false)}>Отмена</button>
      </div>
    </> : <div className="studio-row">
      <button type="submit" className="button primary" disabled={busy || limited && !models.length}><Check size={16}/>Сохранить правило</button>
      {saved && <button type="button" className="mc-line mc-remove" disabled={busy} onClick={() => setDeleting(true)}><Trash2 size={15}/>Удалить правило</button>}
    </div>}
  </form>;
}

function Policies({data, execute, busy}) {
  const [selected, setSelected] = useState({scope:'all', target:'all'});
  const [message, setMessage] = useState(null);
  const {scope, target} = selected;
  const targets = recipients(data, scope);
  const saved = data.policies.find(rule => rule.scope === scope && rule.target === target);
  function select(scope, target) {
    setMessage(null);
    setSelected({scope, target});
  }
  async function save(method, body) {
    setMessage(null);
    try {
      await execute('/model-center/policy', options(method, body));
      setMessage({ok:true, text:method === 'DELETE' ? 'Правило удалено' : 'Правило сохранено'});
    } catch (e) {setMessage({ok:false, text:e.message});}
  }
  return <div className="mc-columns">
    <section className="studio-card">
      <h2><KeyRound size={18}/>{saved ? 'Изменить правило' : 'Новое правило'}</h2>
      <div className="studio-fields">
        <label>Кому назначить
          <select value={scope} disabled={busy} onChange={e => select(e.target.value, e.target.value === 'all' ? 'all' : '')}>
            {Object.entries(scopes).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        {scope !== 'all' && <label>{scope === 'project' ? 'Мой проект' : scopes[scope]}
          <select disabled={busy || !targets.length} value={target} onChange={e => select(scope, e.target.value)}>
            <option value="">{targets.length ? 'Выберите из списка' : 'Список пуст'}</option>
            {targets.map(item => <option key={item.id} value={item.id}>{item.username || item.name}</option>)}
            {saved && !targets.some(row => row.id === target) && <option value={target}>Недоступно</option>}
          </select>
        </label>}
      </div>
      {target && <PolicyEditor key={scope + target + JSON.stringify(saved)} {...{data, saved, scope, target, busy, save}}/>}
      {message && <p role={message.ok ? 'status' : 'alert'}>{message.text}</p>}
    </section>
    <section className="studio-card">
      <h2>Правила · {data.policies.length}</h2>
      <small>Доступны только модели, разрешённые всеми подходящими правилами. Действует самый строгий режим.</small>
      {data.policies.length ? <div className="mc-choices">
        {data.policies.map(rule => <button key={rule.scope + rule.target} type="button" disabled={busy}
          aria-pressed={rule === saved} onClick={() => select(rule.scope, rule.target)}>
          <strong>{policyName(data, rule)}</strong>
          <small>{rule.scope !== 'all' && scopes[rule.scope] + ' · '}{modeLabels[rule.mode]} · {rule.models ? 'Моделей ' + rule.models.length : 'Все допустимые модели'}</small>
        </button>)}
      </div> : <p className="mc-muted">Правил пока нет.</p>}
    </section>
  </div>;
}


function UserCost({api, execute, user, busy, revision}) {
  const path = '/users/' + encodeURIComponent(user.id) + '/budget';
  const {data, error, pending} = useSnapshot(api, path, revision);
  const [draft, setDraft] = useState(null);
  const [message, setMessage] = useState(null);
  const ceiling = data?.ceiling_usd ?? 0;
  const used = data?.used_usd ?? 0;
  const limit = parseDollars(draft ?? ceiling);
  async function save(event) {
    event.preventDefault();
    if (busy || pending || limit == null || limit === ceiling) return;
    setMessage(null);
    try {
      await execute(path, options('PUT', {ceiling_usd:limit}));
      setDraft(null);
      setMessage({ok:true, text:limit ? 'Лимит сохранён' : 'Ограничение администратора снято'});
    } catch (e) {setMessage({ok:false, text:e.message});}
  }
  if (error) return <p role="alert">Не удалось загрузить расходы. {error}</p>;
  if (!data) return <Progress label="Загружаются расходы"/>;
  return <form className="mc-form" onSubmit={save}>
    <div className="mc-cost">
      <small>Потрачено за {new Date().toLocaleString('ru-RU', {month:'long', year:'numeric', timeZone:'UTC'})} (UTC)</small>
      <div><strong>{money(used)}</strong> {ceiling ? 'из ' + money(ceiling) : '· без лимита администратора'}</div>
      {ceiling > 0 && <progress aria-label="Расход в пределах лимита администратора" value={used} max={ceiling}/>}
      {ceiling > 0 && used >= ceiling && <p className="mc-caution">Лимит исчерпан</p>}
    </div>
    <label>Месячный лимит, USD
      <input inputMode="decimal" autoComplete="off" disabled={busy || pending} required value={draft ?? ceiling}
        onChange={event => {setMessage(null); setDraft(event.target.value);}}/>
    </label>
    {limit == null ? <p role="alert">Введите число от 0 до 1 000 000, до шести знаков после запятой.</p>
      : limit > 0 && limit <= used && limit !== ceiling && <p className="mc-caution">При этом лимите бюджет уже исчерпан.</p>}
    <small>0 снимает ограничение администратора. Личный бюджет пользователя сохраняется.</small>
    <div><button className="button primary" disabled={busy || pending || limit == null || limit === ceiling}>
      <Check size={16}/>Сохранить лимит
    </button></div>
    {message && <p role={message.ok ? 'status' : 'alert'}>{message.text}</p>}
  </form>;
}

function Costs({users, ...props}) {
  const [selected, setSelected] = useState(users[0]?.id || '');
  const [query, setQuery] = useState('');
  const rows = users.filter(user => matches(user.username, query));
  const current = rows.find(user => user.id === selected);
  if (!users.length) return <p className="mc-empty mc-card">Нет пользователей для настройки лимитов.</p>;
  return <div className="mc-columns mc-cost-columns">
    <section className="studio-card">
      <h2>Пользователи · {users.length}</h2>
      <Find label="Поиск по логину" query={query} onChange={setQuery}/>
      <div className="mc-choices">
        {rows.map(user => <button key={user.id} type="button" disabled={props.busy}
          onClick={() => setSelected(user.id)} aria-pressed={user.id === selected}>{user.username}</button>)}
        {!rows.length && <small>Пользователи не найдены.</small>}
      </div>
    </section>
    <section className="studio-card">
      {current ? <>
        <h2><Wallet size={18}/>{current.username}</h2>
        <UserCost key={current.id} user={current} {...props}/>
        <small>Лимит в долларах действует отдельно от лимита токенов. Если задан бюджет, модели с неизвестным тарифом недоступны.</small>
      </> : <p>Выберите пользователя.</p>}
    </section>
  </div>;
}

export default function ModelCenter({api, onChange, onConnections, nerGuard}) {
  const [tab, setTab] = useState('overview');
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const [syncError, setSyncError] = useState('');
  const {data, error, pending} = useSnapshot(api, '/model-center', revision);
  const busy = saving || pending;
  async function execute(path, options) {
    setSaving(true);
    setSyncError('');
    try {
      const result = await api(path, options);
      setRevision(n => n + 1);
      try {await onChange?.();}
      catch {setSyncError('Не удалось обновить настройки чата. Перезагрузите страницу.');}
      return result;
    } finally {setSaving(false);}
  }
  return <div className="workspace-page catalog-scroll" role="region" aria-label="Центр моделей" tabIndex={0}>
    <section className="studio model-center">
      <div className="studio-row studio-heading">
        <div className="studio-id"><span><Cpu size={24}/></span>
          <div><h1>Центр моделей</h1><small>Работа моделей, доступ и бюджет</small></div>
        </div>
        <div className="mc-line">
          <button type="button" className="button secondary" title="Обновить" aria-label="Обновить центр моделей" disabled={busy}
            onClick={() => setRevision(n => n + 1)}><RefreshCw className={pending ? 'spin' : ''} size={16}/></button>
          {onConnections && <button type="button" className="button secondary" disabled={saving} onClick={onConnections}
            aria-label="Подключения" title="Подключения">
            <Plug size={16}/><span className="mc-desktop">Подключения</span></button>}
        </div>
      </div>
      <nav className="studio-tabs" aria-label="Управление моделями">
        {tabs.map(([id, label, Icon]) => <button type="button" key={id} disabled={saving} className="mc-line"
          aria-pressed={tab === id} onClick={() => setTab(id)}><Icon size={15}/>{label}</button>)}
      </nav>
      <NerStudio active={tab==='ner'} {...{api,execute,saving,revision,nerGuard}}/>
      {pending && !data && <Progress label="Загружаются модели"/>}
      {error && <p role="alert">Не удалось обновить центр моделей. {error}</p>}
      {syncError && <p role="alert">{syncError}</p>}
      {data && tab === 'overview' && <Overview models={data.models} execute={execute} busy={busy || !!error}/>}
      {data && tab === 'policies' && <Policies data={data} execute={execute} busy={busy || !!error}/>}
      {data && tab === 'cost' && <Costs users={data.users} {...{api, revision, execute, busy}}/>}
    </section>
  </div>;
}
