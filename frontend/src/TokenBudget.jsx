import React, {useEffect, useId, useRef, useState} from 'react';
import {Gauge, RefreshCw, TriangleAlert, X} from 'lucide-react';
import {answerAllowance, availableTokens} from './token-budget';

const number = new Intl.NumberFormat('ru-RU');
const month = new Intl.DateTimeFormat('ru-RU', {month:'long',year:'numeric',timeZone:'UTC'});
const plurals = new Intl.PluralRules('ru-RU');
const count = n => number.format(n) + ' ' + ({one:'токен',few:'токена'}[plurals.select(n)] || 'токенов');
const labels = {user:'Мой лимит на месяц', project:'Мой лимит в проекте на месяц', run:'Вся команда за запуск'};

function useLimits(api, path, active, busy) {
  const [snapshot, setSnapshot] = useState(null);
  const [revision, setRevision] = useState(0);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    setPending(true);
    if (!active || busy) return;
    const controller = new AbortController();
    const {signal} = controller;
    setError('');
    api(path, {signal, cache:'no-store'}).then(data => {
      if (!signal.aborted) setSnapshot({path, data});
    }).catch(e => {
      if (!signal.aborted) setError(e.message);
    }).finally(() => { if (!signal.aborted) setPending(false); });
    const focus = () => setRevision(v => v + 1);
    window.addEventListener('focus', focus);
    return () => {
      controller.abort();
      window.removeEventListener('focus', focus);
    };
  }, [api, path, active, busy, revision]);
  async function save(changes) {
    const data = await api(path.split('?')[0], {method:'PUT',body:JSON.stringify(changes)});
    setSnapshot({path, data});
    setError('');
  }
  return {data:snapshot?.path === path ? snapshot.data : null, pending, error, save,
    refresh:() => setRevision(v => v + 1)};
}

export function useTokenBudget(api, project, busy, active = true) {
  const path = '/budgets' + (project ? '?project_id=' + encodeURIComponent(project.id) : '');
  const limits = useLimits(api, path, active, busy);
  const remaining = availableTokens(limits.data);
  return {...limits, project, busy, remaining, blocked:remaining === 0};
}

function LimitInput({label, value, onChange, disabled}) {
  return <label className="token-limit">
    {label}
    <input aria-label={label} type="number" inputMode="numeric" min="0" max="1000000000" step="1" required
      autoComplete="off" disabled={disabled} value={value} onChange={e => onChange(e.target.value)}/>
  </label>;
}

function Usage({item}) {
  const {used, remaining, reserved, estimated} = item;
  return <div className="token-usage">
    {remaining != null && <progress aria-label="Расход с учётом резерва" value={used + reserved} max={used + reserved + remaining}/>}
    <small>Потрачено {number.format(used)}{estimated > 0 && ' (из них по оценке ' + number.format(estimated) + ')'}
      {reserved > 0 && ' · в резерве ' + number.format(reserved)}
      {remaining != null && ' · осталось ' + number.format(remaining)}</small>
  </div>;
}

function stopReason({user, project, ceiling}) {
  const item = user.remaining === 0 ? user : project;
  if (item?.reserved) return 'Свободных токенов нет. Дождитесь завершения активных запросов и обновите остаток.';
  if (item === project) return 'Ваш лимит в проекте исчерпан. Увеличьте его или дождитесь начала следующего месяца.';
  if (ceiling && user.used >= ceiling) return 'Лимит администратора исчерпан. Обратитесь к администратору или дождитесь начала следующего месяца.';
  return 'Месячный лимит исчерпан. Увеличьте его или дождитесь начала следующего месяца.';
}

function BudgetDialog({budget, estimate, hasFiles, calls, onClose}) {
  const {data, remaining, error, pending, busy, project} = budget;
  const dialog = useRef(null);
  const [draft,setDraft] = useState({});
  const [saving,setSaving] = useState(false);
  const [failure,setFailure] = useState('');
  useEffect(() => {dialog.current.showModal();}, []);
  async function apply(event) {
    event.preventDefault();
    if (busy || saving || pending) return;
    const changes = Object.fromEntries(Object.entries(draft).map(([scope,value]) => [scope,Number(value)]));
    if (project) changes.project_id = project.id;
    setSaving(true);setFailure('');
    try {
      await budget.save(changes);
      dialog.current.close();
    } catch (e) {
      setFailure(e.message);
      setSaving(false);
    }
  }
  return <dialog className="dialog-settings token-budget" aria-label="Бюджет токенов" ref={dialog} onClose={onClose}
    onCancel={e => {e.stopPropagation(); if (saving) e.preventDefault();}}>
    <header className="dialog-settings-heading">
      <h2>Бюджет токенов</h2>
      <button type="button" className="chat-toolbar-button" aria-label="Закрыть бюджет" disabled={saving}
        onClick={() => dialog.current.close()}><X size={18}/></button>
    </header>
    <form onSubmit={apply}>
      {estimate > 0 && <div className="token-estimate">
        <strong>На запрос ≈ {count(estimate)}</strong>
        <small>Учтены текст и контекст{hasFiles && ', а также примерный объём вложений'}.
          {' '}{calls > 1 ? 'В расчёте ' + calls + ' вызова модели, на каждый ответ заложено ' : 'На ответ заложено '}{count(answerAllowance)}.
          {' '}Фактический расход зависит от инструкций, инструментов и длины ответа.</small>
      </div>}
      {remaining === 0 ? <p role="alert">{stopReason(data)}</p> :
        remaining != null && estimate > remaining && <p role="status">Оценка выше остатка. Ответ может быть неполным. Сократите запрос или увеличьте лимит.</p>}
      {busy && <small>После завершения запуска расход обновится и лимиты можно будет изменить.</small>}
      {pending && !busy && <small role="status">Проверяю лимиты…</small>}
      {error && <p role="alert">Не удалось обновить бюджет. {error}</p>}
      {data && <>
        <small>За {month.format(new Date(data.month + '-01T00:00:00Z'))} (UTC) · 0 отключает ваш лимит</small>
        {Object.keys(labels).filter(scope => data[scope]).map(scope => <section key={scope}>
          <LimitInput label={labels[scope]} value={draft[scope] ?? data[scope].limit} disabled={busy || saving}
            onChange={value => setDraft(previous => ({...previous, [scope]:value}))}/>
          {scope === 'project' && <small>Только ваш расход в проекте «{project.title}»</small>}
          {scope === 'run' ? <small>Агент и помощники делят этот лимит. При активном бюджете один ответ модели ограничен 4 096 токенами.</small> : <Usage item={data[scope]}/>}
          {scope === 'user' && data.ceiling > 0 && <small>Лимит администратора — {count(data.ceiling)} в месяц. Он действует и при нуле в поле выше.</small>}
        </section>)}
        {!project && <small>Чтобы задать лимит проекта, откройте обычный диалог в проекте.</small>}
      </>}
      {failure && <p role="alert">Не удалось сохранить лимиты. {failure}</p>}
      <footer>
        <button type="button" className="button secondary" disabled={pending || saving} onClick={budget.refresh}>
          <RefreshCw size={14}/>Обновить</button>
        <button type="submit" className="button primary" disabled={!data || pending || saving || !Object.keys(draft).length}>Сохранить лимиты</button>
      </footer>
    </form>
  </dialog>;
}

export default function TokenBudget({budget, estimate, hasFiles, calls = 1}) {
  const [open,setOpen] = useState(false);
  const id = useId();
  const {blocked, remaining, error} = budget;
  const warning = error || (remaining != null && estimate > remaining);
  const label = blocked ? 'Лимит токенов исчерпан' :
    estimate ? '≈ ' + count(estimate) + (remaining == null ? '' : ' · доступно ' + number.format(remaining)) :
    remaining != null ? 'Доступно ' + count(remaining) : 'Бюджет токенов';
  return <>
    <button type="button" className="token-meter" aria-label="Бюджет токенов" aria-haspopup="dialog" aria-describedby={id}
      data-warning={!!warning || blocked} title="Оценка расхода и лимиты токенов" onClick={() => setOpen(true)}>
      {blocked || warning ? <TriangleAlert size={14}/> : <Gauge size={15}/>}
      <span id={id}>{label}{error && ' · проверьте лимиты'}</span>
    </button>
    {open && <BudgetDialog {...{budget, estimate, hasFiles, calls}} onClose={() => setOpen(false)}/>}
  </>;
}

export function AdminBudget({api, userId, busy, setBusy, notify}) {
  const [open,setOpen] = useState(false);
  const [value,setValue] = useState(null);
  const [failure,setFailure] = useState('');
  const limits = useLimits(api, '/users/' + encodeURIComponent(userId) + '/budget', open, false);
  async function apply(event) {
    event.preventDefault();
    if (busy || limits.pending || value == null) return;
    setBusy(true);setFailure('');
    try {
      await limits.save({ceiling:Number(value)});
      setValue(null);
      notify('Лимит токенов сохранён');
    } catch (e) {setFailure(e.message);}
    finally {setBusy(false);}
  }
  return <details className="admin-budget" onToggle={e => {
    setOpen(e.currentTarget.open);
    if (!e.currentTarget.open) {setValue(null);setFailure('');}
  }}>
    <summary>Бюджет токенов</summary>
    {limits.pending && <small>Проверяю лимит…</small>}
    {limits.error && <p role="alert">Не удалось проверить лимит. {limits.error}{' '}
      <button type="button" className="button secondary" onClick={limits.refresh}>Повторить</button></p>}
    {limits.data && <form onSubmit={apply}>
      <LimitInput label="Лимит пользователя на месяц" value={value ?? limits.data.ceiling} onChange={setValue} disabled={busy}/>
      <small>Потрачено за месяц (UTC) · {count(limits.data.used)}. Пользователь не может превысить этот лимит. 0 снимает ограничение администратора.</small>
      {failure && <p role="alert">Не удалось сохранить лимит. {failure}</p>}
      <button className="button secondary" disabled={busy || limits.pending || value == null}>Сохранить лимит</button>
    </form>}
  </details>;
}
