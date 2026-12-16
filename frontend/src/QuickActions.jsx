import React, {useEffect, useRef, useState} from 'react';
import {ArrowRight, FilePenLine, FileText, FolderCog, List, Mail, Pencil, Plus, Search, Star, X} from 'lucide-react';
import QuickActionCategories from './QuickActionCategories';

const PAGE_SIZE = 10;
const MAX_ACTIONS = 100;
const MAX_PINNED = 6;
const empty = {title: '', description: '', mode: 'prompt', prompt: '', pinned: false, category: '', agent: null};
const matchesCategory = (action, category) => category === null || action.category === category;

function ActionIcon({mode, ...props}) {
  const Icon = mode === 'inbox' ? Mail : mode === 'draft' ? FilePenLine : FileText;
  return <Icon {...props} aria-hidden="true"/>;
}

export default function QuickActions({api, agents, onRun, disabled, reportError}) {
  const [catalog, setCatalog] = useState(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState(null);
  const [page, setPage] = useState(0);
  const [editing, setEditing] = useState(null);
  const [managingCategories, setManagingCategories] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const dialog = useRef(null);
  const search = useRef(null);
  const rows = catalog?.actions || [];
  const pinned = rows.filter(action => action.pinned);
  const counts = new Map();
  for (const {category: name} of rows) {
    if (name) counts.set(name, (counts.get(name) || 0) + 1);
  }
  const categories = [...counts.keys()].sort((a, b) => a.localeCompare(b, 'ru'));
  const selectedCategory = category && !categories.includes(category) ? null : category;
  const normalized = query.trim().toLocaleLowerCase();
  const matches = rows.map((action, index) => ({action, index})).filter(({action}) => matchesCategory(action, selectedCategory) &&
    [action.title, action.description].some(value => value.toLocaleLowerCase().includes(normalized)));
  const last = Math.max(0, Math.ceil(matches.length / PAGE_SIZE) - 1);
  const currentPage = Math.min(page, last);
  const first = currentPage * PAGE_SIZE;

  useEffect(() => {
    const request = new AbortController();
    api('/quick-actions', {signal: request.signal}).then(response => {if (!request.signal.aborted) setCatalog(response);})
      .catch(failure => {if (!request.signal.aborted) reportError(failure);});
    return () => request.abort();
  }, [api]);

  useEffect(() => {
    if (open && !dialog.current.open) dialog.current.showModal();
  }, [open]);

  function show() {
    setQuery(''); setCategory(null); setPage(0); setEditing(null); setManagingCategories(false); setError(''); setOpen(true);
  }

  function returnToList() {
    setEditing(null);
    setManagingCategories(false);
    setError('');
    requestAnimationFrame(() => search.current?.focus());
  }

  async function persist(data, path = '/quick-actions') {
    setSaving(true);
    setError('');
    try {
      const saved = await api(path, {method: 'PUT', body: JSON.stringify({...data, revision: catalog.revision})});
      setCatalog(saved);
      return saved;
    } catch (failure) {
      setError(failure.message);
      return false;
    } finally {setSaving(false);}
  }

  async function save(event) {
    event.preventDefault();
    const {index, action} = editing;
    const actions = index === null ? [...rows, action] : rows.map((item, row) => row === index ? action : item);
    const saved = await persist({actions});
    if (saved) {
      if (index === null) {
        const newCategory = saved.actions.at(-1).category || (selectedCategory === null ? null : '');
        const count = saved.actions.filter(item => matchesCategory(item, newCategory)).length;
        setCategory(newCategory); setQuery(''); setPage(Math.floor((count - 1) / PAGE_SIZE));
      }
      returnToList();
    }
  }

  async function remove() {
    if (await persist({actions: rows.filter((_, index) => editing.index !== index)})) returnToList();
  }

  async function saveCategory(original, name) {
    const saved = await persist({category: original, name}, '/quick-actions/category');
    if (saved && original === category) {setCategory(saved.category); setPage(0);}
    return !!saved;
  }

  async function reload() {
    setSaving(true);
    try {setCatalog(await api('/quick-actions')); returnToList();}
    catch (failure) {setError(failure.message);}
    finally {setSaving(false);}
  }

  function change(field, value) {
    setEditing(current => ({...current, action: {...current.action, [field]: value,
      ...(field === 'mode' && value !== 'draft' ? {agent: null} : {})}}));
  }

  function togglePin(index) {
    persist({actions: rows.map((item, row) => row === index ? {...item, pinned: !item.pinned} : item)});
  }

  function run(action) {
    dialog.current?.close();
    onRun(action);
  }

  return <section className="quick-actions" aria-label="Быстрые действия">
    <div className="quick-actions-heading"><h3>Быстрые действия</h3>
      <button type="button" className="button secondary" disabled={!catalog || disabled} onClick={show}><List size={16}/>Все действия</button></div>
    <div className="suggestion-grid">{pinned.map((item, index) =>
      <button type="button" className="suggestion floating-tile rounded-2xl" key={index} disabled={disabled} onClick={() => onRun(item)}>
        <span className={'suggestion-icon color-' + index % 2}><ActionIcon mode={item.mode} size={19}/></span>
        <strong>{item.title}<ArrowRight size={15}/></strong>{item.description && <small>{item.description}</small>}
      </button>)}</div>
    {open && <dialog ref={dialog} className="quick-actions-dialog" aria-labelledby="quick-actions-title" onClose={() => setOpen(false)}
      onCancel={event => {if (editing || managingCategories || saving) {event.preventDefault(); if (!saving) returnToList();}}}>
      <header className="quick-dialog-heading"><h2 id="quick-actions-title">{managingCategories ? 'Категории быстрых действий' : editing ? (editing.index === null ? 'Новое действие' : 'Редактировать действие') : 'Все быстрые действия'}</h2>
        <button type="button" className="quick-icon-button" aria-label="Закрыть быстрые действия" disabled={saving} onClick={() => dialog.current.close()}><X size={20}/></button></header>
      {error && <div role="alert" className="quick-action-error">{error}
        <button type="button" className="button secondary" disabled={saving} onClick={reload}>Обновить список</button></div>}
      {managingCategories ? <QuickActionCategories categories={categories} counts={counts} saving={saving} onSave={saveCategory} onBack={returnToList}/>
      : editing ? <form className="quick-action-editor" onSubmit={save}>
        <fieldset disabled={saving}>
          <label>Название<input autoFocus required maxLength={80} value={editing.action.title} onChange={event => change('title', event.target.value)}/></label>
          <label>Категория<input list="quick-action-category-names" maxLength={50} value={editing.action.category}
            placeholder="Выберите или введите название" onChange={event => change('category', event.target.value)}/></label>
          <datalist id="quick-action-category-names">{categories.map(name => <option key={name} value={name}/>)}</datalist>
          <label>Текст запроса<textarea required maxLength={4000} rows={5} value={editing.action.prompt} onChange={event => change('prompt', event.target.value)}/></label>
          <small>{'Добавьте {{Тема}} или {{Формат:Список|Таблица}}, чтобы перед отправкой заполнить поля и проверить черновик.'}</small>
          <details className="quick-action-options"><summary>Дополнительно</summary>
            <label>Краткое описание<input maxLength={160} value={editing.action.description} onChange={event => change('description', event.target.value)}/></label>
            <label>При нажатии<select value={editing.action.mode} onChange={event => change('mode', event.target.value)}>
              <option value="prompt">Отправить запрос</option><option value="draft">Подготовить запрос в поле ввода</option>
              <option value="inbox">Разобрать входящие письма</option></select></label>
            {editing.action.mode === 'draft' && <label>Агент<select value={editing.action.agent || ''} onChange={event => change('agent', event.target.value || null)}>
              <option value="">Текущий агент или обычный чат</option>
              {editing.action.agent && !agents.some(agent => agent.name === editing.action.agent) &&
                <option value={editing.action.agent}>{editing.action.agent} · недоступен</option>}
              {agents.map(agent => <option key={agent.name} value={agent.name}>{agent.display_name}</option>)}
            </select></label>}
          </details>
          <div className="button-row quick-action-editor-footer"><button type="submit" className="button primary">{saving ? 'Сохраняем…' : 'Сохранить'}</button>
            <button type="button" className="button secondary" onClick={returnToList}>К списку</button>
            {editing.index !== null && <button type="button" className="button secondary quick-action-remove" onClick={remove}>Убрать действие</button>}
          </div>
        </fieldset>
      </form> : <>
        <div className="quick-action-toolbar"><label className="source-search"><Search size={16}/><input ref={search} autoFocus type="search"
          aria-label="Поиск быстрых действий" placeholder="Поиск по названию или описанию" value={query}
          onChange={event => {setQuery(event.target.value); setPage(0);}}/></label>
          <select className="quick-action-filter" aria-label="Фильтр по категории"
            value={selectedCategory === null ? 'all' : ':' + selectedCategory} onChange={event => {
              setCategory(event.target.value === 'all' ? null : event.target.value.slice(1)); setPage(0);
            }}>
            <option value="all">Все категории</option><option value=":">Без категории</option>
            {categories.map(name => <option key={name} value={':' + name}>{name}</option>)}
          </select>
          <button type="button" className="button secondary" disabled={saving} onClick={() => {setError(''); setManagingCategories(true);}}>
            <FolderCog size={16}/>Категории</button>
          <button type="button" className="button primary" disabled={saving || rows.length >= MAX_ACTIONS} onClick={() => {
            setError(''); setEditing({index: null, action: {...empty, pinned: pinned.length < MAX_PINNED, category: selectedCategory ?? ''}});
          }}><Plus size={16}/>Добавить</button>
        </div>
        {rows.length >= MAX_ACTIONS && <p className="muted">В каталоге 100 действий.</p>}
        <ul className="quick-action-list">{matches.slice(first, first + PAGE_SIZE).map(({action, index}) => {
          const pinTitle = action.pinned ? 'Открепить' : 'Закрепить';
          const limitReached = !action.pinned && pinned.length >= MAX_PINNED;
          return <li key={index}>
            <button type="button" className="quick-action-run" disabled={saving || disabled} onClick={() => run(action)}>
              <ActionIcon size={17} mode={action.mode}/><span><strong>{action.title}</strong>{action.description && <small>{action.description}</small>}</span>
              {action.category && <span className="quick-action-category">{action.category}</span>}
            </button>
            <button type="button" className="quick-icon-button quick-pin" disabled={saving || limitReached} aria-pressed={action.pinned}
              aria-label={`${pinTitle} «${action.title}»`} title={limitReached ? 'Уже закреплено 6 действий' : pinTitle} onClick={() => togglePin(index)}>
              <Star size={17} aria-hidden="true"/></button>
            <button type="button" className="quick-icon-button" disabled={saving} aria-label={`Редактировать «${action.title}»`} title="Редактировать"
              onClick={() => {setError(''); setEditing({index, action: {...action}});}}><Pencil size={17} aria-hidden="true"/></button>
          </li>;
        })}</ul>
        {!matches.length && <p className="muted">{rows.length ? 'Действия не найдены.' : 'Добавьте первое быстрое действие.'}</p>}
        {matches.length > PAGE_SIZE && <nav className="quick-action-pagination" aria-label="Страницы каталога">
          <button type="button" className="button secondary" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Назад</button>
          <span>{first + 1}–{Math.min(first + PAGE_SIZE, matches.length)} из {matches.length}</span>
          <button type="button" className="button secondary" disabled={currentPage === last} onClick={() => setPage(currentPage + 1)}>Далее</button>
        </nav>}
      </>}
    </dialog>}
  </section>;
}
