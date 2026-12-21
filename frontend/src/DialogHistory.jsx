import {RecentStatus} from './HistoryProgress';
import React, {useEffect, useRef, useState} from 'react';
import {ArrowLeft, Link2, Loader2, MessageSquare, Search, X} from 'lucide-react';

const sourceFields = item => ({session_id: item.session_id || item.id, agent: item.agent || null});
const identity = item => (item.agent || '') + '/' + (item.session_id || item.id);

export default function DialogHistory({api, sessions, recent, model, onOpen, onAttach, onClose, onKnowledge}) {
  const [config, setConfig] = useState(null);
  const [mode, setMode] = useState('text');
  const [query, setQuery] = useState('');
  const [result, setResult] = useState(null);
  const [preview, setPreview] = useState(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const dialog = useRef(null);
  const operation = useRef(null);

  useEffect(() => {
    dialog.current.showModal();
    const configRequest = new AbortController();
    api('/dialog-history/config', {signal: configRequest.signal}).then(settings => {
      if (configRequest.signal.aborted) return;
      setConfig(settings);
      setMode(settings.enabled ? 'semantic' : 'text');
    }).catch(failure => {if (!configRequest.signal.aborted) setError(failure.message);});
    return () => {configRequest.abort(); operation.current?.abort();};
  }, [api]);

  const post = (path, body, signal) => api(path, {method: 'POST', body: JSON.stringify(body), signal});

  async function run(kind, task) {
    if (operation.current) return null;
    const request = new AbortController();
    operation.current = request;
    setPending(kind);
    setError('');
    try {
      return await task(request.signal);
    } catch (failure) {
      if (!request.signal.aborted) setError(failure.message);
      return null;
    } finally {
      operation.current = null;
      setPending('');
    }
  }

  async function search(searchQuery, searchMode) {
    await run('search', async signal => {
      let previousRemaining = Infinity;
      while (!signal.aborted) {
        const response = await post('/dialog-history/search', {
          query: searchQuery, mode: searchMode, confirmed: searchMode === 'semantic',
        }, signal);
        if (signal.aborted) return;
        setResult({...response, query: searchQuery, mode: searchMode});
        if (!response.remaining || response.remaining >= previousRemaining) return;
        previousRemaining = response.remaining;
      }
    });
  }

  async function summarize(item) {
    const response = await run('summary', signal => post('/dialog-history/summary', {
      ...sourceFields(item), model, query: result?.query || null, message_id: item.message_id || null,
    }, signal));
    if (response) setPreview({...response, newId: crypto.randomUUID().replaceAll('-', '')});
  }

  async function attach(event) {
    event.preventDefault();
    const created = await run('attach', signal => post('/dialog-history/attach', {
      ...sourceFields(preview.source), summary: preview.summary, new_session_id: preview.newId,
    }, signal));
    if (created) {
      dialog.current.close();
      onAttach(created);
    }
  }

  const rows = result?.dialogs || sessions.slice(0, 12);
  return <dialog ref={dialog} className="quick-actions-dialog" aria-labelledby="dialog-search-title" onClose={onClose}
    onCancel={event => {if (pending === 'attach') event.preventDefault();}}>
    <header className="quick-dialog-heading">
      <h2 id="dialog-search-title">{preview ? 'Сводка для нового диалога' : 'Поиск по диалогам'}</h2>
      <button type="button" className="quick-icon-button" aria-label="Закрыть" disabled={pending === 'attach'}
        onClick={() => dialog.current.close()}><X size={20}/></button>
    </header>
    {error && <p className="quick-action-error" role="alert">{error}</p>}
    {preview ? <form className="quick-action-editor" onSubmit={attach}>
      <fieldset disabled={!!pending}>
        <p className="muted text-sm mt-3">{preview.source.title}</p>
        <label>Контекст<textarea required rows={10} maxLength={4000} value={preview.summary}
          onChange={event => setPreview({...preview, summary: event.target.value})}/></label>
        <div className="button-row quick-action-editor-footer">
          <button type="submit" className="button primary"><Link2 size={16}/>{pending === 'attach' ? 'Подключаю…' : 'Подключить в новый диалог'}</button>
          <button type="button" className="button secondary" onClick={() => {setPreview(null); setError('');}}><ArrowLeft size={16}/>К результатам</button>
        </div>
      </fieldset>
    </form> : <>
      <form className="quick-action-toolbar" onSubmit={event => {event.preventDefault(); search(query.trim(), mode);}}>
        <label className="source-search"><Search size={16}/><input autoFocus required type="search" maxLength={500}
          aria-label="Запрос по диалогам" placeholder="Например, что решили по срокам поставки" value={query}
          disabled={!!pending} onChange={event => setQuery(event.target.value)}/></label>
        <select aria-label="Режим поиска" className="quick-action-filter" value={mode} disabled={!!pending}
          onChange={event => setMode(event.target.value)}>
          <option value="semantic" disabled={!config?.enabled}>По смыслу</option>
          <option value="text">По тексту</option>
        </select>
        <button type="submit" className="button primary" disabled={!query.trim() || !!pending}>Найти</button>
      </form>
      {mode === 'semantic' && <p className="muted text-sm">Поиск передаёт запрос и фрагменты вашей истории модели {config.provider} · {config.model}.</p>}
      {config && !config.enabled && <button type="button" className="button secondary" onClick={onKnowledge}>Настроить модель для поиска по смыслу</button>}
      {pending && <div className="flex items-center gap-2 my-3" role="status"><Loader2 size={16} className="spin"/>
        {pending === 'summary' ? 'Готовлю сводку из фрагментов…' : 'Ищу диалоги…'}
        {pending === 'search' && <button type="button" className="button secondary"
          onClick={() => operation.current?.abort()}>Остановить поиск</button>}</div>}
      {result?.remaining > 0 && <div className="flex flex-wrap items-center gap-2 my-3">
        <span className="muted text-sm" role="status">Осталось проиндексировать сообщений: {result.remaining}</span>
        <button type="button" className="button secondary" disabled={!!pending}
          onClick={() => search(result.query, result.mode)}>Продолжить поиск</button>
      </div>}
      {result?.truncated && <p className="muted text-sm">Показана часть результатов. Уточните запрос или продолжите поиск.</p>}
      {!result && !pending && <RecentStatus recent={recent}/>}
      {!rows.length && !pending && (result || recent.status === 'ready') && <p className="muted">{result ? 'Диалоги не найдены.' : 'Здесь появятся ваши диалоги.'}</p>}
      {!!rows.length && <p className="muted text-sm mt-3">Для сводки выбранная модель чата получает текстовые фрагменты одного диалога.</p>}
      <ul className="list-none m-0 p-0 grid gap-2">
        {rows.map(item => <li className="floating-tile rounded-xl border p-3" key={identity(item)}>
          <button type="button" className="quick-action-run p-0" disabled={!!pending}
            onClick={() => {dialog.current.close(); onOpen({...item, id: item.session_id || item.id});}}>
            <MessageSquare size={16}/><strong>{item.title}</strong>
          </button>
          <time className="muted text-sm block mb-2" dateTime={item.created}>{new Date(item.created).toLocaleDateString('ru-RU')}</time>
          {item.snippet && <p className="muted text-sm whitespace-pre-wrap break-words my-2">{item.snippet}</p>}
          <button type="button" className="button secondary" disabled={!!pending || model.startsWith('demo:')}
            onClick={() => summarize(item)}><Link2 size={15}/>Подключить контекст</button>
        </li>)}
      </ul>
      {rows.length > 0 && model.startsWith('demo:') && <p className="muted text-sm">Выберите модель чата для подготовки сводки.</p>}
    </>}
  </dialog>;
}
