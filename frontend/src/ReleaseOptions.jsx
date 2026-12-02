import React, {useEffect, useRef, useState} from 'react';

const emptyPage = {options: [], next_cursor: '', loading: false, error: ''};

export function useReleaseOptions(api, source, enabled, filters, delay = 0) {
  const query = filters ? '?' + new URLSearchParams(filters) : '';
  const path = enabled ? `/releases/options/${source}${query}` : '';
  const [page, setPage] = useState(emptyPage);
  const active = useRef(null);

  async function load(cursor = '') {
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    setPage(previous => ({...(cursor && previous.path === path ? previous : emptyPage), path, loading: true, error: ''}));
    const next = cursor ? (query ? '&' : '?') + 'cursor=' + encodeURIComponent(cursor) : '';
    try {
      const data = await api(path + next, {signal: request.signal});
      if (request.signal.aborted) return;
      setPage(previous => {
        const options = new Map((cursor ? previous.options : []).map(item => [item.value, item]));
        data.options.forEach(item => options.set(item.value, item));
        return {path, options: [...options.values()].sort((a, b) => a.name.localeCompare(b.name, 'ru', {numeric: true})),
          next_cursor: data.next_cursor, loading: false, error: ''};
      });
    } catch (error) {
      if (!request.signal.aborted) setPage(previous => ({...previous, loading: false, error: error.message}));
    }
  }

  useEffect(() => {
    if (!path) return;
    const timer = setTimeout(load, delay);
    return () => {clearTimeout(timer); active.current?.abort();};
  }, [api, path, delay]);

  const state = path && page.path === path ? page : {...emptyPage, loading: !!path};
  return {...state, enabled: !!path, more: () => load(state.next_cursor)};
}

export function ReleaseSelect({label, placeholder, empty = 'Нет доступных вариантов', catalog, value, onChange, saved, required = true}) {
  const options = saved && !catalog.options.some(item => item.value === saved.value)
    ? [saved, ...catalog.options] : catalog.options;
  const selected = options.find(item => item.value === value)?.value || '';
  const firstOption = catalog.loading && !options.length ? 'Загрузка…' : catalog.error && !options.length ? 'Список недоступен'
    : catalog.enabled && !options.length && !catalog.next_cursor ? empty : placeholder;
  return <div className="release-select">
    <label>{label}<select required={required} value={selected} disabled={!catalog.enabled || !options.length}
      onChange={event => onChange(options.find(item => item.value === event.target.value))}>
      <option value="" disabled={required}>{firstOption}</option>
      {options.map(item => <option key={item.value} value={item.value}>{item.name}{item.code && item.code !== item.name ? ' (' + item.code + ')' : ''}</option>)}
    </select></label>
    {catalog.error && <p className="release-select-error" role="alert">{catalog.error}</p>}
    {(catalog.next_cursor || catalog.error) && <button type="button" className="button secondary" disabled={catalog.loading}
      onClick={catalog.more} aria-label={`${catalog.error ? 'Повторить загрузку' : 'Загрузить ещё'} · ${label}`}>
      {catalog.loading ? 'Загружаю…' : catalog.error ? 'Повторить' : 'Загрузить ещё'}
    </button>}
  </div>;
}
