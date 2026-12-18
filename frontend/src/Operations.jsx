import React, {useEffect, useState} from 'react';
import {mailProgressText} from './chat-activity';
import {isMailReader,mailSources} from './mail-batch';
import {Activity, ArrowUpRight, BarChart3, CheckCircle2, CircleAlert, Clock3, Coins, Download, FileText, RefreshCw, Workflow} from 'lucide-react';

const number = new Intl.NumberFormat('ru-RU');
const compact = new Intl.NumberFormat('ru-RU', {notation: 'compact', maximumFractionDigits: 1});
const moment = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
const calendar = new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'short', timeZone: 'UTC'});
const month = new Intl.DateTimeFormat('ru-RU', {month: 'short', year: '2-digit', timeZone: 'UTC'});
const periods = {'7d': '7 дней', '30d': '30 дней', '90d': '90 дней', '365d': 'Год', all: 'Всё время'};
const statuses = {
  queued: {label: 'В очереди', icon: Clock3},
  running: {label: 'В работе', icon: Activity}, waiting: {label: 'Ждёт согласования', icon: Clock3},
  done: {label: 'Завершён', icon: CheckCircle2}, error: {label: 'Ошибка', icon: CircleAlert},
  partial: {label: 'Частично готов', icon: CircleAlert},
  interrupted: {label: 'Прерван', icon: CircleAlert}, cancelled: {label: 'Остановлен', icon: Clock3},
};
const phases = {starting: 'Подготовка', thinking: 'Модель готовит ответ', analysis: 'Обработка результата',
  reading: 'Читает договор', reviewing: 'Проверяет условия', synthesizing: 'Собирает выводы', report: 'Сохраняет отчёт Word',
  tool: 'Выполняется навык', confirmation: 'Требуется решение пользователя'};
const roles = {coordinator: 'Основной агент', contract: 'Проверка договора', annexes: 'Сверка приложений'};
const stages = {working:'В работе', queued: 'В очереди', approval: 'Ждёт согласования', reading: 'Читает документы',
  reviewing: 'Проверяет', collecting: 'Собирает выводы', synthesizing: 'Готовит итог', done: 'Готово',
  partial: 'Частично готово', error: 'Ошибка', cancelled: 'Остановлен'};
const origins = {chat: 'Диалог', schedule: 'По расписанию', folder_review: 'Автопроверка договора', word: 'Word', vscode: 'VS Code', api: 'API',
  studio: 'Конструктор', mattermost: 'Mattermost', telegram: 'Telegram', xmpp: 'XMPP'};
const dayLabel = key => (key.length === 7 ? month : calendar).format(new Date(key + (key.length === 7 ? '-01' : '') + 'T00:00:00Z'));

function Metric({label, value, note, icon: Icon}) {
  return <article className="ops-tile ops-metric"><span className="ops-metric-icon"><Icon size={16}/></span>
    <div><small>{label}</small><strong>{number.format(value)}</strong>{note && <small>{note}</small>}</div>
  </article>;
}

function UsageChart({series}) {
  const [picked, setPicked] = useState('');
  const [hovered, setHovered] = useState('');
  const maximum = Math.max(1, ...series.map(point => point.total_tokens));
  const point = series.find(row => row.date === (hovered || picked)) ||
    [...series].reverse().find(row => row.total_tokens) || series.at(-1);
  const ticks = new Set([0, ...[.25, .5, .75, 1].map(f => Math.round((series.length - 1) * f))]);
  return <section className="ops-tile ops-chart">
    <div className="ops-card-title"><div><h2>Расход во времени</h2><p>Даты в UTC</p></div>
      {point && <div className="ops-chart-value"><strong>{number.format(point.total_tokens)}</strong><small>{dayLabel(point.date)}</small></div>}
    </div>
    {series.some(row => row.total_tokens > 0) ? <>
      <div className="ops-chart-scroll">
        <div className="ops-plot" style={{'--period-count': series.length}}>
          <div className="ops-axis" aria-hidden="true">
            {[1, .75, .5, .25, 0].map(fraction => <span key={fraction}>{compact.format(maximum * fraction)}</span>)}
          </div>
          <div className="ops-columns" onMouseLeave={() => setHovered('')}>
            {series.map((row, index) => {
              const input = Math.min(row.input_tokens, row.total_tokens);
              const output = Math.min(row.output_tokens, row.total_tokens - input);
              const remaining = row.total_tokens - input - output;
              return <div className="ops-column" key={row.date}>
                <button type="button" className="ops-bar" data-current={point?.date === row.date}
                  style={{height: row.total_tokens ? `max(4px, ${100 * row.total_tokens / maximum}%)` : '4px'}}
                  onMouseEnter={() => setHovered(row.date)} onFocus={() => setHovered(row.date)}
                  onBlur={() => setHovered('')} onClick={() => setPicked(row.date)}
                  title={`${dayLabel(row.date)}: ${number.format(row.total_tokens)}`}
                  aria-label={`${dayLabel(row.date)}, ${number.format(row.total_tokens)} токенов`}>
                  <span className="ops-in" style={{flexGrow: input}}/>
                  <span className="ops-out" style={{flexGrow: output}}/>
                  {remaining > 0 && <span className="ops-unsplit" style={{flexGrow: remaining}}/>}
                </button>
                {ticks.has(index) && <small aria-hidden="true">{dayLabel(row.date)}</small>}
              </div>;
            })}
          </div>
        </div>
      </div>
      <div className="ops-legend">
        <span><i className="ops-in"/>Входящие</span><span><i className="ops-out"/>Исходящие</span>
        {series.some(row => row.total_tokens > row.input_tokens + row.output_tokens) && <span><i className="ops-unsplit"/>Без разбивки</span>}
      </div>
    </> : <div className="ops-empty"><BarChart3 size={22}/>За этот период данных о токенах пока нет</div>}
  </section>;
}

function Ranking({title, rows, choose}) {
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? rows : rows.slice(0, 6);
  const maximum = Math.max(1, rows[0]?.total_tokens || 0);
  return <section className="ops-tile ops-ranking">
    <div className="ops-card-title"><h2>{title}</h2></div>
    {visible.length ? <ul>
      {visible.map(item => <li key={item.name}>
        <div>{choose ? <button className="ops-link" onClick={() => choose(item.name)}>{item.name}</button> :
          <span>{item.name}</span>}<strong>{number.format(item.total_tokens)}</strong></div>
        <div className="ops-ranking-track" aria-hidden="true"><i style={{width: `${100 * item.total_tokens / maximum}%`}}/></div>
        {!!item.unreported && <small>Без данных о токенах · {number.format(item.unreported)}</small>}
      </li>)}
    </ul> : <div className="ops-empty">Данных пока нет</div>}
    {rows.length > 6 && <button className="ops-link ops-more" onClick={() => setExpanded(!expanded)}>
      {expanded ? 'Свернуть' : `Показать все (${rows.length})`}
    </button>}
  </section>;
}

function RunRow({row, onOpen, showAccount, display, busy}) {
  const {label, icon: Icon} = statuses[row.status];
  const activity = phases[row.phase];
  const mailProgress = row.status==='running' && mailProgressText(row);
  const detail = (row.phase==='tool'||row.phase==='confirmation') && isMailReader(row.detail)
    ? 'Чтение почты · '+mailSources[row.detail] : row.detail;
  const sessionUrl = row.conversation ? `/api/conversations/${row.session_id}` :
    `/api/sessions/${encodeURIComponent(row.agent)}/${row.session_id}`;
  return <details className="ops-run">
    <summary className="ops-run-summary">
      <span className={`ops-run-icon ops-${row.status}`}><Icon size={18}/></span>
      <span className="ops-run-title"><strong>{row.title || display(row.agent)}</strong>
        {mailProgress && <small>{mailProgress}</small>}
        <small>{[origins[row.source] || row.source, row.title && display(row.agent), row.versions?.agent && 'Версия '+row.versions.agent, showAccount && row.account, row.model].filter(Boolean).join(' · ')}</small>
      </span>
      <span className={`ops-badge ops-${row.status}`}>{label}</span>
      <time dateTime={row.started}>{moment.format(new Date(row.started))}</time>
    </summary>
    <div className="ops-run-body">
      {row.versions?.guides && Object.keys(row.versions.guides).length>0&&
        <p>Инструкции Markdown · {Object.entries(row.versions.guides).map(([name,n])=>name+' v'+n).join(', ')}</p>}
      {activity && <p><strong>{activity}</strong>{detail && ` · ${detail}`}</p>}
      {!activity && !mailProgress && detail && <p role={row.status === 'error' ? 'alert' : undefined}>{detail}</p>}
      {row.team.length > 0 && <ul className="ops-team">
        {row.team.map(member => <li key={member.role}><strong>{roles[member.role] || 'Помощник'}</strong>
          {member.agent && <small>{[display(member.agent),member.model, member.tokens!=null&&number.format(member.tokens)+' токенов'].filter(Boolean).join(' · ')}</small>}<span>{stages[member.stage] || member.stage}</span>
          {member.detail && <small>{member.detail}</small>}</li>)}
      </ul>}
      <p className="ops-run-tokens"><Coins size={15}/><strong>{number.format(row.total_tokens)} токенов</strong>
        {row.calls > 0 && <span>{number.format(row.calls)} вызовов модели</span>}
        {row.unreported > 0 && <span>Без данных о токенах · {number.format(row.unreported)}</span>}
      </p>
      {row.own && (row.session_id || row.files.length > 0) && <div className="ops-run-actions">
        {row.session_id && <button className="button secondary" disabled={busy} onClick={() =>
          onOpen({id: row.session_id, agent: row.agent, scope: row.conversation ? 'conversation' : 'agent'})}>Открыть диалог <ArrowUpRight size={14}/></button>}
        {row.message_id && <a className="button secondary" href={`${sessionUrl}/messages/${row.message_id}/word`} download>
          <FileText size={14}/>Отчёт Word</a>}
        {row.files.map(file => <a className="button secondary" key={file.id}
          href={file.extension === 'png' ? `/api/images/${file.id}` : `/api/files/${file.id}/download`}
          download={file.name}><Download size={14}/>{file.name || 'Скачать файл'}</a>)}
      </div>}
    </div>
  </details>;
}

export default function Operations({api, isAdmin, busy, onOpen, display}) {
  const [tab, setTab] = useState('runs');
  const [scope, setScope] = useState(isAdmin ? 'all' : 'mine');
  const [account, setAccount] = useState('');
  const [model, setModel] = useState('');
  const [period, setPeriod] = useState('30d');
  const [filter, setFilter] = useState('all');
  const [refresh, setRefresh] = useState(0);
  const [accounts, setAccounts] = useState([]);
  const query = `${tab}?${new URLSearchParams(tab === 'runs' ? {scope, account} : {scope, account, model, period})}`;
  const [result, setResult] = useState({query: '', data: null, error: ''});
  const data = result.query === query ? result.data : null;
  const error = result.query === query ? result.error : '';
  useEffect(() => {
    const controller = new AbortController();
    const update = () => api('/operations/' + query, {signal: controller.signal}).then(response => {
      if (!controller.signal.aborted) {
        setResult({query, data: response, error: ''});
        if (scope === 'all') setAccounts(response.accounts);
      }
    }).catch(error => {
      if (!controller.signal.aborted) setResult({query, data: null, error: error.message});
    });
    update();
    const interval = setInterval(() => {if (!document.hidden) update();}, tab === 'runs' ? 3500 : 15000);
    return () => {controller.abort(); clearInterval(interval);};
  }, [api, query, scope, tab, refresh]);

  const runs = data?.runs || [];
  const active = runs.filter(row => row.status === 'running').length;
  const queued = runs.filter(row => row.status === 'queued').length;
  const waiting = runs.filter(row => row.status === 'waiting').length;
  const done = runs.filter(row => row.status === 'done').length;
  const issues = ['error', 'interrupted', 'partial'];
  const failed = runs.filter(row => issues.includes(row.status)).length;
  const filteredRuns = runs.filter(row => filter === 'all' || row.status === filter ||
    (filter === 'issues' && issues.includes(row.status)));
  const totals = data?.totals;
  return <div className="workspace-page ops-page" aria-label="Запуски и токены">
    <header className="ops-header">
      <div><h1>{tab === 'runs' ? 'Запуски' : 'Токены'}</h1>
        <p>{tab === 'runs' ? 'Ход выполнения, согласования и готовые файлы' : 'Расход моделей по дням и пользователям'}</p></div>
      <button className="button secondary ops-refresh" aria-label="Обновить данные" onClick={() => setRefresh(refresh + 1)}>
        <RefreshCw size={15}/><span>Обновить</span>
      </button>
    </header>
    <div className="ops-toolbar">
      <div className="ops-switch" aria-label="Раздел">
        <button aria-pressed={tab === 'runs'} onClick={() => setTab('runs')}><Workflow size={16}/>Запуски</button>
        <button aria-pressed={tab === 'tokens'} onClick={() => setTab('tokens')}><BarChart3 size={16}/>Токены</button>
      </div>
      <div className="ops-filters">
        {isAdmin && <select aria-label="Пользователь" value={scope === 'mine' ? 'mine' : account && 'account:' + account}
          onChange={event => {
            const value = event.target.value;
            setScope(value === 'mine' ? 'mine' : 'all'); setAccount(value.startsWith('account:') ? value.slice(8) : ''); setModel('');
          }}>
          <option value="">Все пользователи</option><option value="mine">Мои данные</option>
          {accounts.map(name => <option key={name} value={'account:' + name}>{name}</option>)}
        </select>}
        {tab === 'tokens' && <><select aria-label="Период" value={period} onChange={event => setPeriod(event.target.value)}>
          {Object.entries(periods).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>
          <select aria-label="Модель" value={model} onChange={event => setModel(event.target.value)}>
            <option value="">Все модели</option>
            {[...new Set([...(data?.model_options || []), ...(model ? [model] : [])])].map(name => <option key={name}>{name}</option>)}
          </select></>}
      </div>
    </div>
    {error ? <div className="ops-empty ops-tile" role="alert">{error}</div> :
      !data ? <div className="ops-empty ops-tile" role="status">Загружаем данные…</div> :
      tab === 'runs' ? <>
        <div className="ops-metrics">
          <Metric label="В работе" value={active} icon={Activity} note={queued ? `В очереди · ${number.format(queued)}` : ''}/>
          <Metric label="Ждут согласования" value={waiting} icon={Clock3}/>
          <Metric label="Завершены" value={done} icon={CheckCircle2}/><Metric label="Требуют внимания" value={failed} icon={CircleAlert}/>
        </div>
        <section className="ops-tile ops-runs">
          <div className="ops-card-title"><div><h2>Последние запуски</h2><p>До 100 на выбранного пользователя или на всю платформу</p></div>
            <select aria-label="Статус" value={filter} onChange={event => setFilter(event.target.value)}>
              <option value="all">Все статусы</option>
              <option value="issues">Требуют внимания</option>
              {Object.entries(statuses).map(([key, value]) => <option key={key} value={key}>{value.label}</option>)}
            </select></div>
          {filteredRuns.length ? filteredRuns.map(row => <RunRow key={row.id} row={row} onOpen={onOpen} display={display}
            busy={busy} showAccount={scope === 'all'}/>) :
            <div className="ops-empty"><Workflow size={22}/>{runs.length ? 'Запусков с этим статусом нет' : 'Здесь появятся новые запуски'}</div>}
        </section>
      </> : <>
        <div className="ops-metrics">
          <Metric label="Всего токенов" value={totals.total_tokens} icon={Coins}/>
          <Metric label="Входящие" value={totals.input_tokens} icon={BarChart3}/>
          <Metric label="Исходящие" value={totals.output_tokens} icon={BarChart3}/>
          <Metric label="Вызовы моделей" value={totals.calls} icon={Activity}
            note={totals.unreported ? `Без данных о токенах · ${number.format(totals.unreported)}` : ''}/>
        </div>
        <UsageChart key={query} series={data.series}/>
        <div className="ops-breakdowns">
          <Ranking title="По моделям" rows={data.models} choose={setModel}/>
          {scope === 'all' && <Ranking title="По пользователям" rows={data.users}/>}
        </div>
        <p className="ops-footnote">Учёт начинается с обновления. Расход берётся из ответов API моделей.</p>
      </>}
  </div>;
}
