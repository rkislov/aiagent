import React, {useEffect, useState} from 'react';
import {Folder, Inbox, RefreshCw, Send} from 'lucide-react';

const roles = {inbox:'Входящие', sent:'Отправленные', drafts:'Черновики', archive:'Архив',
  junk:'Спам', trash:'Корзина', all:'Вся почта', flagged:'Помеченные'};

export default function MailFolders({api, source, saved, draft, onChange}) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const [query, setQuery] = useState('');
  const selected = [...new Set(draft.folders.filter(name => name.trim()))];
  const ready = saved.enabled && !draft.password && draft.username === saved.username &&
    (source !== 'imap' || ['host','port','security'].every(field => draft[field] === saved[field]));

  useEffect(() => {
    setItems(null);
    setError('');
    setQuery('');
    if (!ready) return;
    const controller = new AbortController();
    const {signal} = controller;
    setLoading(true);
    api('/connections/settings/' + source + '/folders', {method:'POST', body:'{}', signal, cache:'no-store'})
      .then(result => { if (!signal.aborted) setItems(result.folders); })
      .catch(err => { if (!signal.aborted) setError(err.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, source, ready, revision, saved.username, saved.host, saved.port, saved.security]);

  const options = new Map((items || []).map(folder => [folder.name, {
    ...folder, role: folder.role || (/^sent(?: items| mail)?$/i.test(folder.name) ? 'sent' : null)
  }]));
  for (const name of selected) {
    if (!options.has(name)) options.set(name, {name, missing:items !== null});
  }
  const search = query.trim().toLocaleLowerCase();
  const visible = [...options.values()].filter(({name,role}) =>
    (name + ' ' + (roles[role] || '')).toLocaleLowerCase().includes(search));
  return <section className="mail-folders" aria-label="Разрешённые папки">
    <div className="mail-folder-heading">
      <strong>Разрешённые папки · {selected.length}</strong>
      {ready && <button type="button" className="button secondary" disabled={loading}
        onClick={() => setRevision(value => value + 1)}><RefreshCw size={14}/>Обновить</button>}
    </div>
    <small className="muted">{ready ? 'Агент сможет читать только выбранные папки. Изменения вступят в силу после сохранения.'
      : 'Сохраните и включите подключение, чтобы получить список папок.'}</small>
    {ready && loading && <small role="status">Получаю список папок…</small>}
    {ready && error && <small role="alert" className="source-error">{error} Список разрешений не изменён.</small>}
    {ready && items?.length === 0 && <small>Сервер не вернул доступных папок.</small>}
    {options.size > 6 && <input type="search" aria-label="Поиск папки" placeholder="Найти папку"
      value={query} onChange={e => setQuery(e.target.value)}
      onKeyDown={e => {if (e.key === 'Enter') e.preventDefault();}}/>}
    <div className="mail-folder-list">
      {visible.map(({name, role, missing}) => {
        const Icon = role === 'inbox' ? Inbox : role === 'sent' ? Send : Folder;
        const checked = selected.includes(name);
        return <label key={name} className="checkbox-label">
          <input type="checkbox" checked={checked} onChange={() => onChange(checked
            ? selected.filter(value => value !== name) : [...selected, name])}/>
          <Icon size={16} aria-hidden="true"/><span>{name}</span>
          {missing ? <small>Нет в списке сервера</small> :
            roles[role] && name !== roles[role] && <small>{roles[role]}</small>}
        </label>;
      })}
      {search && !visible.length && <small>Папки не найдены</small>}
    </div>
    {draft.enabled && !selected.length && <small role="alert">Выберите хотя бы одну папку или выключите подключение.</small>}
    <details><summary>Указать папки вручную</summary>
      <label>По одному точному имени на строку
        <textarea rows={3} value={draft.folders.join('\n')} onChange={e => onChange(e.target.value.split('\n'))}/>
      </label>
    </details>
  </section>;
}
