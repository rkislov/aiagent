import {HistoryProgress} from './HistoryProgress';
import React, {useEffect, useRef, useState} from 'react';
import {ArchiveRestore, MessageSquare, Search, X} from 'lucide-react';

export default function ChatArchive({api, onClose, onOpen, onRestore}) {
  const dialog = useRef(null);
  const [rows, setRows] = useState(null);
  const [filter, setFilter] = useState('');
  const [restoring, setRestoring] = useState('');
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  useEffect(() => {dialog.current.showModal();}, []);
  useEffect(() => {
    setError('');
    const controller = new AbortController();
    api('/conversations?archived=true', {signal: controller.signal}).then(setRows).catch(failure => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [api, attempt]);

  async function restore(row) {
    setError('');
    setRestoring(row.id);
    try {
      await onRestore(row);
      setRows(current => current.filter(item => item.id !== row.id || item.scope !== row.scope || item.agent !== row.agent));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setRestoring('');
    }
  }
  const visible = rows?.filter(row => row.title.toLowerCase().includes(filter.trim().toLowerCase()));
  return <dialog ref={dialog} onClose={onClose} className="dialog-settings archive-dialog" aria-labelledby="archive-title"
    onClick={event => {if (event.target === event.currentTarget) dialog.current.close();}}>
    <div className="dialog-settings-layout">
      <header className="dialog-settings-heading"><h2 id="archive-title">Архив диалогов</h2>
        <button type="button" className="chat-toolbar-button" aria-label="Закрыть архив" onClick={() => dialog.current.close()}><X size={20}/></button></header>
      <div className="archive-dialog-body">
        <label className="dialog-settings-search"><Search size={16}/><input autoFocus type="search" value={filter}
          aria-label="Поиск по архиву" placeholder="Поиск по названию" onChange={event => setFilter(event.target.value)}/></label>
        {error && <p role="alert" className="account-editor-error">{error}</p>}
        {!rows && error && <button className="button secondary" type="button" onClick={() => retry(n => n + 1)}>Повторить</button>}
        {!rows && !error && <HistoryProgress skeleton>Загружаю архив…</HistoryProgress>}
        {visible?.length === 0 && <p className="muted">{rows.length ? 'Диалоги по этому названию не найдены.' : 'В архиве пока нет диалогов.'}</p>}
        <ul className="archive-list">{visible?.map(row => <li key={`${row.scope}:${row.agent}:${row.id}`}>
          <button type="button" className="archive-open" onClick={() => {dialog.current.close(); onOpen(row);}}>
            <MessageSquare size={16}/><span>{row.title}</span></button>
          <button type="button" className="chat-toolbar-button" title="Восстановить диалог" aria-label={'Восстановить диалог ' + row.title}
            disabled={!!restoring} onClick={() => restore(row)}><ArchiveRestore size={18}/></button>
        </li>)}</ul>
      </div>
    </div>
  </dialog>;
}
