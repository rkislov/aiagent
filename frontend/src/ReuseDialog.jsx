import React, {useEffect, useRef, useState} from 'react';
import {Bookmark, Loader2, Pencil, Plus, Search, Undo2, X} from 'lucide-react';

const blankRule = {text: '', scope: 'personal', target: '', enabled: true};

const scopes = {personal: 'Личное', project: 'Проект', agent: 'Агент', folder: 'Умная папка'};

function origin(scope, name) {
  return [scopes[scope], name].filter(Boolean).join(' · ');
}

function SkipRule({id, memory}) {
  const skipped = memory.skipped.includes(id);
  return <button type="button" className="memory-once" aria-pressed={skipped}
    title={skipped ? 'Использовать в следующем запросе' : 'Пропустить только в следующем запросе'}
    onClick={() => memory.toggle(id)}>
    {skipped ? <><Undo2 size={14}/>Вернуть</> : 'Пропустить один раз'}
  </button>;
}

export function AppliedRules({message, memory, onEdit}) {
  return <details className="memory-applied">
    <summary>Правила из памяти · {message.memoryRules.length}</summary>
    <ul>{message.memoryRules.map((text, index) => {
      const row = message.memorySources?.[index];
      return <li key={index}>
        <div>{row && <small>{origin(row.scope, row.label)}</small>}{text}</div>
        {row && memory && <div className="memory-tools">
          {memory.applies(row) && <SkipRule id={row.id} memory={memory}/>}
          <button type="button" className="quick-icon-button" aria-label="Изменить правило" title="Изменить правило"
            onClick={() => onEdit(row.id)}><Pencil size={15}/></button>
        </div>}
      </li>;
    })}</ul>
  </details>;
}

export default function ReuseDialog({api, request, agents, folders, memory, onClose, notify}) {
  const {kind, source, speaker} = request;
  const actionMode = kind === 'action';
  const dialog = useRef(null);
  const [projects, setProjects] = useState([]);
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState('');
  const [rules, setRules] = useState([]);
  const [rule, setRule] = useState(kind === 'rule' ? {...blankRule, ...(speaker ? {scope: 'agent', target: speaker} : {})} : null);
  const [action, setAction] = useState({title: '', category: '', prompt: '', mode: 'draft', agent: speaker || null});
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(kind === 'manage' || !!source);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    dialog.current.showModal();
    const controller = new AbortController();
    const {signal} = controller;
    if (actionMode) {
      api('/quick-actions', {signal}).then(({actions}) => {
        if (!signal.aborted) setCategories([...new Set(actions.map(item => item.category).filter(Boolean))].sort());
      }).catch(() => {});
    }
    if (!actionMode) {
      api('/projects', {signal}).then(rows => {
        if (!signal.aborted) setProjects(rows);
      }).catch(() => {if (!signal.aborted) setError('Не удалось загрузить список проектов.');});
    }
    const task = kind === 'manage' ? api('/memory/rules', {signal}) : source && api('/reuse-answer', {
      method: 'POST', body: JSON.stringify({...source, kind}), signal,
    });
    if (task) task.then(result => {
      if (signal.aborted) return;
      if (kind === 'manage') {
        setRules(result);
        if (request.editId) {
          const selected = result.find(item => item.id === request.editId);
          if (selected) openRule(selected);
          else setError('Это правило уже удалено. В истории сохранена его прежняя версия.');
        }
      }
      else if (actionMode) setAction(current => ({...current, ...result}));
      else setRule(current => ({...current, text: result.text}));
    }).catch(failure => {if (!signal.aborted) setError(failure.message);})
      .finally(() => {if (!signal.aborted) setLoading(false);});
    return () => controller.abort();
  }, []);

  function openRule(item) {
    setRule(item);
    setConfirmDelete(false);
    setError('');
  }

  function label(item) {
    if (item.scope === 'project') return projects.find(row => row.id === item.target)?.title || 'Проект недоступен';
    if (item.scope === 'agent') return agents.find(agent => agent.name === item.target)?.display_name || item.target;
    if (item.scope === 'folder') return folders.find(folder => folder.id === item.target)?.name || 'Удалённая папка';
    return '';
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    setError('');
    try {
      if (actionMode) {
        await api('/quick-actions', {method: 'POST', body: JSON.stringify(action)});
        notify('Действие добавлено в каталог');
      } else {
        const {id, ...draft} = rule;
        const saved = await api('/memory/rules' + (id ? '/' + id : ''), {
          method: id ? 'PUT' : 'POST', body: JSON.stringify(draft),
        });
        if (kind === 'manage') {
          setQuery('');
          setScope('');
          if (id && memory?.skipped.includes(id)) memory.toggle(id);
          setRules(current => id ? current.map(item => item.id === id ? saved : item) : [saved, ...current]);
          openRule(null);
          return;
        }
        notify('Правило сохранено в памяти');
      }
      dialog.current.close();
    } catch (failure) {setError(failure.message);}
    finally {setSaving(false);}
  }

  async function remove() {
    setSaving(true);
    setError('');
    try {
      await api('/memory/rules/' + rule.id, {method: 'DELETE'});
      if (memory?.skipped.includes(rule.id)) memory.toggle(rule.id);
      setRules(current => current.filter(item => item.id !== rule.id));
      openRule(null);
    } catch (failure) {setError(failure.message);}
    finally {setSaving(false);}
  }

  const visible = rules.filter(item => (!scope || scope === item.scope) &&
    (item.text + ' ' + label(item)).toLowerCase().includes(query.trim().toLowerCase()));
  const targets = rule?.scope === 'project' ? projects.map(row => [row.id, row.title]) :
    rule?.scope === 'agent' ? agents.map(agent => [agent.name, agent.display_name]) :
    folders.map(folder => [folder.id, folder.name]);
  const title = actionMode ? 'Сохранить как быстрое действие' : kind === 'rule' ? 'Запомнить правило' : 'Мои правила';

  return <dialog ref={dialog} className="quick-actions-dialog" aria-labelledby="reuse-title" onClose={onClose}
    onCancel={event => {if (saving) event.preventDefault();}}>
    <header className="quick-dialog-heading"><h2 id="reuse-title">{title}</h2>
      <button type="button" className="quick-icon-button" aria-label="Закрыть" disabled={saving} onClick={() => dialog.current.close()}><X size={20}/></button>
    </header>
    {loading && <p className="flex items-center gap-2" role="status"><Loader2 className="spin" size={16}/>
      {source ? 'Готовлю черновик…' : 'Загружаю правила…'}</p>}
    {error && <p role="alert" className="quick-action-error">{error}</p>}
    {!loading && (actionMode || rule ? <form className="quick-action-editor" onSubmit={save}>
      <fieldset disabled={saving}>
        {actionMode ? <>
          <label>Название<input required maxLength={80} value={action.title} onChange={event => setAction({...action, title: event.target.value})}/></label>
          <label>Категория<input list="reuse-categories" maxLength={50} value={action.category}
            onChange={event => setAction({...action, category: event.target.value})}/></label>
          <datalist id="reuse-categories">{categories.map(name => <option key={name}>{name}</option>)}</datalist>
          <label>Агент<select value={action.agent || ''} onChange={event => setAction({...action, agent: event.target.value || null})}>
            <option value="">Текущий агент или обычный чат</option>
            {agents.map(agent => <option key={agent.name} value={agent.name}>{agent.display_name}</option>)}
          </select></label>
          <label>Текст запроса<textarea required maxLength={4000} rows={6} value={action.prompt}
            onChange={event => setAction({...action, prompt: event.target.value})}/></label>
          <p className="muted text-sm">Действие подставит запрос в поле ввода. Перед отправкой можно прикрепить новый файл.</p>
        </> : <>
          <label>Правило<textarea required maxLength={500} rows={4} value={rule.text}
            onChange={event => setRule({...rule, text: event.target.value})}/></label>
          {!rule.text && source && !error && <p className="muted text-sm">Сформулируйте правило, которое пригодится в следующих диалогах.</p>}
          <label>Где использовать<select value={rule.scope} onChange={event => setRule({...rule, scope: event.target.value, target: ''})}>
            <option value="personal">Во всех моих диалогах</option>
            <option value="project">В выбранном проекте</option>
            <option value="agent">С выбранным агентом</option>
            <option value="folder">С подключённой умной папкой</option>
          </select></label>
          {rule.scope !== 'personal' && <label>{scopes[rule.scope]}
            <select required value={rule.target} onChange={event => setRule({...rule, target: event.target.value})}>
              <option value="">Выберите</option>
              {rule.target && !targets.some(([id]) => id === rule.target) && <option value={rule.target}>{label(rule)}</option>}
              {targets.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select></label>}
          {rule.id && <label className="checkbox-label"><input type="checkbox" checked={rule.enabled}
            onChange={event => setRule({...rule, enabled: event.target.checked})}/>Использовать правило</label>}
        </>}
        <div className="button-row quick-action-editor-footer">
          <button type="submit" className="button primary">{saving ? 'Сохраняю…' : 'Сохранить'}</button>
          <button type="button" className="button secondary" onClick={() => kind === 'manage' ? openRule(null) : dialog.current.close()}>Отмена</button>
          {rule?.id && <button type="button" className="button secondary quick-action-remove"
            onClick={() => confirmDelete ? remove() : setConfirmDelete(true)}>{confirmDelete ? 'Подтвердить удаление' : 'Удалить правило'}</button>}
        </div>
      </fieldset>
    </form> : <>
      <div className="quick-action-toolbar">
        <label className="source-search"><Search size={16}/><input type="search" aria-label="Поиск правил"
          placeholder="Найти правило" value={query} onChange={event => setQuery(event.target.value)}/></label>
        <select className="quick-action-filter" aria-label="Область правила" value={scope} onChange={event => setScope(event.target.value)}>
          <option value="">Все правила</option>
          {Object.entries(scopes).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
        </select>
        <button type="button" className="button primary" onClick={() => openRule(blankRule)}>
        <Plus size={16}/>Добавить правило</button></div>
      <ul className="quick-action-list memory-list">{visible.map(item => <li key={item.id}>
        <button type="button" className="quick-action-run" onClick={() => openRule(item)}>
          <Bookmark size={16}/><span><strong>{item.text}</strong><small>{origin(item.scope, label(item))}{!item.enabled && ' · Отключено'}</small></span><Pencil size={16}/>
        </button>
        {item.enabled && memory?.applies(item) && <SkipRule id={item.id} memory={memory}/>}
      </li>)}</ul>
      {!!rules.length && !visible.length && <p className="muted">Нет подходящих правил.</p>}
      {!rules.length && <p className="muted">Сохраните правило из ответа в чате или добавьте его вручную.</p>}
      {rules.length > 12 && <p className="muted text-sm">В запрос попадает до 12 правил. Приоритет у правил проекта, агента и папки, затем у новых личных правил.</p>}
    </>)}
  </dialog>;
}
