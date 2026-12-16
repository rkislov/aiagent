import React, {useEffect, useState} from 'react';

export default function MCPAgentTools({api, selected, onChange}) {
  const [servers, setServers] = useState(null);
  const [query, setQuery] = useState('');
  const [chosenOnly, setChosenOnly] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    api('/mcp-connections', {signal: request.signal}).then(result => {if (!request.signal.aborted) setServers(result);})
      .catch(failure => {if (!request.signal.aborted) setError(failure.message);});
    return () => request.abort();
  }, [api]);
  const known = new Set(servers?.flatMap(server => server.tools.map(tool => tool.alias)));
  const words = query.toLowerCase().trim().split(/\s+/);
  const large = known.size > 8;
  const visible = servers?.map(server => ({...server, tools:server.tools.filter(tool => {
    if (!large) return true;
    if (chosenOnly && !selected.includes(tool.alias)) return false;
    const fields = [server.title, tool.name, tool.description].join(' ').toLowerCase();
    return words.every(word => fields.includes(word));
  })})).filter(server => server.tools.length > 0);
  const toggle = alias => onChange(selected.includes(alias) ? selected.filter(value => value !== alias) : [...selected, alias]);
  return <details className="mcp-agent-tools mt-3">
    <summary>Инструменты MCP{selected.length > 0 && ' · ' + selected.length}</summary>
    {error && <p role="alert">{error}</p>}
    {servers && !known.size && <p className="muted">Добавьте сервер и получите каталог в разделе «Подключения → MCP».</p>}
    {large && <div className="mcp-tool-filter">
      <input type="search" aria-label="Поиск инструментов MCP" placeholder="Название, сервер или описание"
        value={query} onChange={event => setQuery(event.target.value)}/>
      <label className="checkbox-label"><input type="checkbox" checked={chosenOnly}
        onChange={event => setChosenOnly(event.target.checked)}/>Только выбранные · {selected.length}</label>
      {selected.length > 8 && <small>Перед каждым шагом агент подбирает до 8 инструментов из разрешённых. Остальные доступны через поиск.</small>}
      {!visible.length && <span role="status">Ничего не найдено</span>}
    </div>}
    <div className="mcp-tool-options">{visible?.map(server => <fieldset key={server.id}>
      <legend>{server.title}{!server.enabled && ' · Выключен'}</legend>
      {server.tools.map(tool => <label className="checkbox-label" key={tool.alias} title={tool.description}>
        <input type="checkbox" checked={selected.includes(tool.alias)} disabled={!selected.includes(tool.alias) && (!server.enabled || selected.length >= 64)}
          onChange={() => toggle(tool.alias)}/>{tool.name}
      </label>)}
    </fieldset>)}</div>
    {servers && selected.some(alias => !known.has(alias)) && <button type="button" className="button secondary" onClick={() => onChange(selected.filter(alias => known.has(alias)))}>
      Убрать недоступные инструменты
    </button>}
  </details>;
}
