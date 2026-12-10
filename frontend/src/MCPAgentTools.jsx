import React, {useEffect, useState} from 'react';

export default function MCPAgentTools({api, selected, onChange}) {
  const [servers, setServers] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    api('/mcp-connections', {signal: request.signal}).then(result => {if (!request.signal.aborted) setServers(result);})
      .catch(failure => {if (!request.signal.aborted) setError(failure.message);});
    return () => request.abort();
  }, [api]);
  const known = new Set(servers?.flatMap(server => server.tools.map(tool => tool.alias)));
  const toggle = alias => onChange(selected.includes(alias) ? selected.filter(value => value !== alias) : [...selected, alias]);
  return <details className="mcp-agent-tools mt-3">
    <summary>Инструменты MCP{selected.length > 0 && ' · ' + selected.length}</summary>
    {error && <p role="alert">{error}</p>}
    {servers && !known.size && <p className="muted">Добавьте сервер и получите каталог в разделе «Подключения → MCP».</p>}
    {servers?.filter(server => server.tools.length > 0).map(server => <fieldset key={server.id}>
      <legend>{server.title}{!server.enabled && ' · Выключен'}</legend>
      {server.tools.map(tool => <label className="checkbox-label" key={tool.alias} title={tool.description}>
        <input type="checkbox" checked={selected.includes(tool.alias)} disabled={!selected.includes(tool.alias) && (!server.enabled || selected.length >= 64)}
          onChange={() => toggle(tool.alias)}/>{tool.name}
      </label>)}
    </fieldset>)}
    {servers && selected.some(alias => !known.has(alias)) && <button type="button" className="button secondary" onClick={() => onChange(selected.filter(alias => known.has(alias)))}>
      Убрать недоступные инструменты
    </button>}
  </details>;
}
