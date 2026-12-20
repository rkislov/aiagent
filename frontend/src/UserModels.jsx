import React, {useEffect, useState} from 'react';
import {Check, Search} from 'lucide-react';

export function useModelChoice(data) {
  const [limited, changeMode] = useState(data.models !== null);
  const [touched, setTouched] = useState(false);
  function setLimited(value) {
    setTouched(true);
    changeMode(value);
  }
  const [selection, setSelection] = useState(() => new Set(
    (data.models || []).filter(id => !data.unavailable.includes(id))));
  const [query, setQuery] = useState('');
  const eligible = new Set(data.eligible);
  const count = limited ? data.eligible.filter(id => selection.has(id)).length : eligible.size;
  const search = query.trim().toLowerCase();
  const shown = data.options.filter(row => row.model.toLowerCase().includes(search));
  const changed = limited ? !data.models || data.unavailable.length > 0 || data.models.length !== selection.size ||
    data.models.some(id => !selection.has(id)) : data.models !== null;
  const warning = limited && !selection.size ? 'Выберите хотя бы одну модель.'
    : limited && selection.size > 1024 ? 'Можно выбрать до 1 024 моделей.' : '';
  function toggle(id) {
    setTouched(true);
    const updated = new Set(selection);
    if (updated.has(id)) updated.delete(id);
    else updated.add(id);
    setSelection(updated);
  }

  return {limited, setLimited, selection, toggle, query, setQuery, shown, count, warning, eligible, changed, touched,
    models:limited ? [...selection] : null};
}

export function ModelFields({data, choice, busy, group=false}) {
  const {limited, setLimited, selection, toggle, query, setQuery, shown, count, warning, eligible} = choice;
  return <div className="model-fields">
    <div className="user-model-mode" role="group" aria-label="Доступ к моделям">
      <button type="button" disabled={busy} aria-pressed={!limited} onClick={() => setLimited(false)}>Все модели</button>
      <button type="button" disabled={busy} aria-pressed={limited} onClick={() => setLimited(true)}>Только выбранные</button>
    </div>
    {limited ? <>
      {data.unavailable.length > 0 && <small className="user-model-warning">
        Эти модели удалены или их подключения изменились. Проверьте их перед сохранением и при необходимости выберите заново.
        <br/>{data.unavailable.join(', ')}
      </small>}
      <div className="account-search-field relative min-w-0">
        <Search size={16} aria-hidden="true"/>
        <input type="search" aria-label="Поиск по модели или провайдеру" placeholder="Модель или провайдер"
          value={query} disabled={busy} onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {if (event.key === 'Enter') event.preventDefault();}}/>
      </div>
      <div className="user-model-list" role="group" aria-label="Список моделей">
        {shown.map(({model, provider}) => <label key={model}>
          <input type="checkbox" checked={selection.has(model)} disabled={busy} onChange={() => toggle(model)}/>
          <span><span className="user-model-provider">{provider}:</span>{model.slice(provider.length + 1)}
            {!eligible.has(model) && <small>Ограничена политикой</small>}
          </span>
        </label>)}
        {!shown.length && <small>{data.options.length ? 'Модели не найдены.' : 'Нет подключённых моделей.'}</small>}
      </div>
    </> : <small>{group ? 'Группа не ограничивает выбор моделей, в том числе новых.' : 'Без личных ограничений, включая модели, которые подключат позже.'}</small>}
    <small>
      {data.effective.mode === 'local' && 'Доступны только локальные модели. '}
      {data.effective.mode === 'masked' && 'Обезличивание обязательно. '}
      {group ? 'Каждому участнику доступны модели, которые разрешены одновременно для него, всех его групп и проекта.'
        : 'Учтены общие правила и ограничения групп. В проектах могут действовать дополнительные ограничения.'}
    </small>
    <div className="user-model-footer">
      <small aria-live="polite" className={!count || warning ? 'user-model-warning' : undefined}>
        {warning || <>
          {limited && <>Выбрано {selection.size} · </>}
          {count ? <>Доступно {count} из {data.options.length}</> : 'Нет доступных моделей'}
        </>}
      </small>
    </div>
  </div>;
}

function ModelSelection({data, save, busy, saved}) {
  const choice = useModelChoice(data);
  const {changed, warning, models} = choice;
  const disabled = busy || !changed || !!warning;
  return <form onSubmit={event => {
    event.preventDefault();
    if (!disabled) save(models);
  }}>
    <ModelFields data={data} choice={choice} busy={busy}/>
    <button type="submit" className="button primary" disabled={disabled}>Сохранить доступ</button>
    {saved && !changed && <small className="user-model-saved" role="status"><Check size={15}/>Доступ сохранён</small>}
  </form>;
}

export default function UserModels({api, userId, busy, setBusy, notify, onSaved}) {
  const path = '/users/' + encodeURIComponent(userId) + '/models';
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!revision) return;
    const controller = new AbortController();
    const {signal} = controller;
    setError('');
    setData(null);
    api(path, {signal, cache:'no-store'}).then(result => {
      if (!signal.aborted) setData(result);
    }).catch(e => {
      if (!signal.aborted) setError('Не удалось загрузить список моделей. ' + e.message);
    });
    return () => controller.abort();
  }, [api, path, revision]);

  async function save(models) {
    setBusy(true);
    setError('');
    setSaved(false);
    try {
      await api(path, {method:'PUT', body:JSON.stringify({models, revision:data.revision})});
      setSaved(true);
      setRevision(n => n + 1);
      onSaved?.();
      notify('Доступ к моделям сохранён.');
    } catch (e) {
      setError(e.status === 409 ? 'Настройки изменились. Обновите список и проверьте выбор.' : e.message);
    } finally {
      setBusy(false);
    }
  }

  return <details className="admin-budget user-models" onToggle={event => {
    if (event.currentTarget.open && !revision) setRevision(1);
  }}>
    <summary>Доступные модели</summary>
    {!data && !error && <small role="status">Загружаю список моделей…</small>}
    {data && <ModelSelection data={data} busy={busy} save={save} saved={saved}/>}
    {error && <p role="alert">{error}{' '}
      <button type="button" className="button secondary" disabled={busy} onClick={() => setRevision(n => n + 1)}>
        Обновить список
      </button>
    </p>}
  </details>;
}
