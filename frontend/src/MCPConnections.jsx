import React, {useEffect, useState} from 'react';
import {Cable, Plus, RefreshCw} from 'lucide-react';

const blank = {title: '', url: '', token: '', enabled: true, clear_token: false};

export default function MCPConnections({api}) {
  const [rows, setRows] = useState([]);
  const [draft, setDraft] = useState(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  useEffect(() => {
    const request = new AbortController();
    api('/mcp-connections', {signal: request.signal}).then(rows => {if (!request.signal.aborted) setRows(rows);})
      .catch(failure => {if (!request.signal.aborted) setError(failure.message);});
    return () => request.abort();
  }, [api]);
  function edit(row) {
    setError(''); setConfirmRemoval(false);
    setDraft(row ? {...blank, id: row.id, title: row.title, url: row.url, enabled: row.enabled} : {...blank});
  }
  async function run(label, action) {
    setPending(label); setError('');
    try {await action();}
    catch (failure) {setError(failure.message);}
    finally {setPending('');}
  }
  function merge(saved) {
    setRows(current => current.some(row => row.id === saved.id)
      ? current.map(row => row.id === saved.id ? saved : row) : [...current, saved]);
  }
  function save(event) {
    event.preventDefault();
    const {id, ...values} = draft;
    return run('Сохраняю подключение', async () => {
      merge(await api('/mcp-connections' + (id ? '/' + id : ''), {
        method: id ? 'PUT' : 'POST', body: JSON.stringify({...values, token: values.token.trim() || null}),
      }));
      setDraft(null);
    });
  }
  const previous = rows.find(row => row.id === draft?.id);
  const change = (field, value) => setDraft(current => ({...current, [field]: value}));
  return <section className="panel mcp-panel">
    <div className="source-form-heading"><h2><Cable size={17}/> Внешние MCP-серверы</h2>
      {!draft && <button type="button" className="button primary" disabled={!!pending} onClick={() => edit(null)}><Plus size={16}/>Добавить сервер</button>}</div>
    <p className="muted">Укажите адрес Streamable HTTP по HTTPS. После получения каталога выберите инструменты в конструкторе агента.</p>
    {error && <p className="quick-action-error" role="alert">{error}</p>}
    {pending && <p role="status">{pending}…</p>}
    {draft ? <form onSubmit={save} className="quick-action-editor">
      <fieldset disabled={!!pending}>
        <label>Название<input required maxLength={80} value={draft.title} onChange={event => change('title', event.target.value)}/></label>
        <label>HTTPS-адрес MCP<input required type="url" maxLength={1000} placeholder="https://example.org/mcp"
          value={draft.url} onChange={event => change('url', event.target.value)}/></label>
        <label>Bearer-токен<input type="password" maxLength={4096} autoComplete="new-password" value={draft.token}
          placeholder={previous?.token_present ? 'Токен сохранён' : 'Если нужен для этого сервера'}
          onChange={event => change('token', event.target.value)}/></label>
        {previous?.token_present && <label className="checkbox-label"><input type="checkbox" checked={draft.clear_token} disabled={!!draft.token}
          onChange={event => change('clear_token', event.target.checked)}/>Очистить сохранённый токен</label>}
        <label className="checkbox-label"><input type="checkbox" checked={draft.enabled}
          onChange={event => change('enabled', event.target.checked)}/>Подключение включено</label>
        <div className="button-row"><button type="submit" className="button primary">Сохранить сервер</button>
          <button type="button" className="button secondary" onClick={() => setDraft(null)}>Отмена</button>
          {draft.id && <button type="button" className="button secondary" onClick={() => {
            if (!confirmRemoval) {setConfirmRemoval(true); return;}
            run('Удаляю подключение', async () => {
              await api('/mcp-connections/' + draft.id, {method: 'DELETE'});
              setRows(current => current.filter(row => row.id !== draft.id));
              setDraft(null);
            });
          }}>{confirmRemoval ? 'Подтвердить удаление сервера' : 'Удалить сервер'}</button>}</div>
      </fieldset>
    </form> : <ul className="quick-action-list">{rows.map(row => <li key={row.id} className="mcp-server-row">
      <div className="min-w-0 flex-1"><strong>{row.title}</strong><small>{row.tools.length} · {row.enabled ? 'Включён' : 'Выключен'}</small>
        {!!row.tools.length && <details><summary>Инструменты</summary>
          <ul>{row.tools.map(tool => <li key={tool.alias}>{tool.name}</li>)}</ul></details>}</div>
      <div className="button-row"><button type="button" className="button secondary" disabled={!!pending || !row.enabled} onClick={() =>
        run('Получаю каталог MCP', async () => merge(await api('/mcp-connections/' + row.id + '/discover', {method: 'POST', body: '{}'})))}>
        <RefreshCw size={15}/>{row.tools.length ? 'Обновить инструменты' : 'Получить инструменты'}</button>
        <button type="button" className="button secondary" disabled={!!pending} onClick={() => edit(row)}>Настроить</button></div>
    </li>)}</ul>}
  </section>;
}
