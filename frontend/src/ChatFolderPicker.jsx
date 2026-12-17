import React, {useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {FolderOpen, Search, X} from 'lucide-react';

const limit = 10;
const fold = text => text.normalize('NFC').toLowerCase().replaceAll('ё', 'е').trim();

export function ChatFolderChips({picker, disabled, open}) {
  const {selected, folders, onChange} = picker;
  const attached = selected.map(id => folders.find(folder => folder.id === id)).filter(Boolean);
  return <>
    {attached.slice(0, 2).map(({id, name}) => <span className="composer-agent folder-chip" key={id}>
      <button type="button" disabled={disabled} onClick={open} aria-haspopup="dialog"
        title={name + ' · Изменить выбор папок'} aria-label={'Изменить выбор папок · ' + name}>
        <FolderOpen size={14}/><strong>{name}</strong>
      </button>
      <button type="button" disabled={disabled} aria-label={'Отключить папку · ' + name}
        title="Отключить от диалога" onClick={() => onChange(selected.filter(key => key !== id))}><X size={14}/></button>
    </span>)}
    {attached.length > 2 && <button type="button" aria-haspopup="dialog" disabled={disabled} onClick={open}
      aria-label={'Показать все подключённые папки · ' + attached.length}
      title={attached.slice(2).map(folder => folder.name).join('\n')}><FolderOpen size={14}/>+{attached.length - 2}</button>}
  </>;
}

export default function ChatFolderPicker({picker, disabled, close, messageField}) {
  const {folders, selected, project, onManage, onChange} = picker;
  const dialog = useRef(null);
  const search = useRef(null);
  const [query, setQuery] = useState('');
  const [checked, setChecked] = useState(selected);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const term = fold(query);
  const matching = folders.filter(folder => fold(folder.name).includes(term));
  const pending = disabled || saving;

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    search.current?.focus();
    return () => node.close();
  }, []);

  async function apply() {
    if (pending) return;
    if (checked.length !== selected.length || checked.some(id => !selected.includes(id))) {
      setSaving(true);
      const ok = await onChange(checked);
      if (!dialog.current) return;
      setSaving(false);
      if (!ok) {setFailed(true); return;}
    }
    close();
    requestAnimationFrame(() => messageField.current?.focus({preventScroll:true}));
  }

  return createPortal(<dialog className="chat-folder-picker" ref={dialog} aria-label="Прикрепить умную папку"
    onCancel={event => {event.preventDefault(); if (!saving) close();}}>
    <header>
      <FolderOpen size={19}/><h2>Прикрепить умную папку</h2>
      <button type="button" disabled={saving} onClick={close} aria-label="Закрыть выбор папок"><X size={17}/></button>
    </header>
    {folders.length ? <>
      <div className="folder-picker-search">
        <Search size={16}/>
        <input ref={search} type="search" autoComplete="off" disabled={saving} placeholder="Поиск по названию"
          onKeyDown={event => {if (event.key === 'Escape') {event.preventDefault(); close();}}}
          aria-label="Поиск папки по названию" value={query} onChange={event => setQuery(event.target.value)}/>
      </div>
      <div className="folder-picker-list" role="group" aria-label="Доступные папки">
        {matching.map(({id, name, count}) => {
          const active = checked.includes(id);
          return <label key={id} className={active ? 'selected' : ''}>
            <input type="checkbox" checked={active} aria-label={name}
              disabled={pending || (!active && checked.length >= limit)}
              onChange={() => setChecked(active ? checked.filter(key => key !== id) : [...checked, id])}/>
            <span>{name}</span><small>Файлы · {count}</small>
          </label>;
        })}
        {!matching.length && <p role="status">Папок с таким названием нет.</p>}
      </div>
      <p role="status">{checked.length} из {limit} · Выбор сохранится для этого диалога.</p>
    </> : <p>{project ? 'Сначала добавьте папки в настройках проекта.' : 'Создайте умную папку и добавьте в неё документы.'}</p>}
    {failed && <p role="alert">Не удалось подключить папки. Повторите попытку.</p>}
    <footer>
      <button type="button" disabled={pending} onClick={() => {close(); onManage();}}>
        {project ? 'Настройки проекта' : 'Открыть умные папки'}
      </button>
      {!!folders.length && <button type="button" className="button primary" disabled={pending}
        onClick={apply}>{saving ? 'Сохраняю…' : 'Готово'}</button>}
    </footer>
  </dialog>, document.body);
}
