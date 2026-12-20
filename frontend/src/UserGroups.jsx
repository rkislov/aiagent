import React, {useEffect, useRef, useState} from 'react';
import {Plus, UsersRound, X} from 'lucide-react';
import {ModelFields, useModelChoice} from './UserModels';
import Progress from './Progress';

export default function UserGroups({api, users, groups, reload, notify, onChanged}) {
  const [draft, setDraft] = useState(null);
  const [filter, setFilter] = useState('');
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const dialog = useRef(null);

  useEffect(() => {
    if (draft && !dialog.current.open) dialog.current.showModal();
    if (!draft && dialog.current.open) dialog.current.close();
  }, [draft]);

  useEffect(() => {
    if (!draft) return;
    const controller = new AbortController();
    const path = '/user-groups/model-options' + (draft.id ? '?group_id='+draft.id : '');
    api(path, {signal:controller.signal, cache:'no-store'}).then(data => {
      if (!controller.signal.aborted) setCatalog(data);
    }).catch(e => {if (!controller.signal.aborted) setError(e.message);});
    return () => controller.abort();
  }, [api, draft]);

  function edit(group) {
    setError('');
    setCatalog(null);
    setRemoving(false);
    setDraft(group);
  }

  async function save(values) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const path = '/user-groups' + (draft.id ? '/' + draft.id : '');
      await api(path, {method: removing ? 'DELETE' : draft.id ? 'PUT' : 'POST',
        ...(removing ? {} : {body: JSON.stringify(values)})});
      await reload();
      onChanged?.();
      notify(removing ? 'Группа удалена' : 'Группа сохранена');
      edit(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const visible = groups?.filter(group => group.name.toLowerCase().includes(filter.trim().toLowerCase()));
  return <section className="panel floating-tile">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2>Группы доступа</h2><p className="muted">Настройте модели и общих агентов для участников группы.</p></div>
      <button className="button primary" disabled={!users || !groups}
        onClick={() => edit({name: '', members: []})}><Plus size={16}/>Создать группу</button>
    </div>
    {!groups ? <Progress label="Загружаются группы"/> : <>
      {groups.length > 0 && <input type="search" aria-label="Поиск групп" placeholder="Поиск групп"
        value={filter} onChange={event => setFilter(event.target.value)}/>}
      {visible.length ? <ul className="access-group-list">{visible.map(group => <li key={group.id}>
        <UsersRound size={19} aria-hidden="true"/>
        <div><strong>{group.name}</strong><p className="muted">Участников: {group.members.length} · {group.model_count == null ? 'Все модели' : 'Выбрано моделей: ' + group.model_count}</p></div>
        <button className="button secondary" onClick={() => edit(group)} aria-haspopup="dialog">Управлять</button>
      </li>)}</ul> : <p className="muted">{groups.length ? 'Группы не найдены.' : 'Групп пока нет.'}</p>}
    </>}
    <dialog className="account-editor floating-tile" ref={dialog} aria-labelledby="group-title"
      onCancel={event => {event.preventDefault(); if (!busy) edit(null);}}>
      {draft && <>
        <div className="account-editor-heading flex items-start justify-between gap-3">
          <h2 id="group-title">{removing ? 'Удалить группу?' : draft.id ? 'Управление группой' : 'Новая группа'}</h2>
          <button type="button" className="icon-button" disabled={busy} aria-label="Закрыть" onClick={() => edit(null)}><X size={18}/></button>
        </div>
        {error && <p className="account-editor-error" role="alert">{error}</p>}
        {catalog ? <GroupForm initial={catalog.group || draft} data={catalog} users={users} busy={busy}
          save={save} removing={removing} setRemoving={setRemoving} close={() => edit(null)}/>
          : !error && <Progress label="Загружаются настройки группы"/>}
        {busy && <Progress label="Обновляется группа"/>}
      </>}
    </dialog>
  </section>;
}


function GroupForm({initial, data, users, busy, save, removing, setRemoving, close}) {
  const [draft, setDraft] = useState(initial);
  const [search, setSearch] = useState('');
  const choice = useModelChoice(data);
  const members = users?.filter(user => user.username.toLowerCase().includes(search.trim().toLowerCase()));
  // Editing only membership must not accidentally drop an unavailable model.
  const changeModels = choice.touched && choice.changed;
  const invalid = !removing && changeModels && !!choice.warning;
  function submit(event) {
    event.preventDefault();
    if (invalid || busy) return;
    save({name:draft.name, members:draft.members, revision:data.revision,
      ...(changeModels ? {models:choice.models} : {})});
  }
  return <form onSubmit={submit}>
    {removing ? <p>Пользователи останутся в платформе. Ограничения моделей группы «{initial.name}» перестанут действовать. Агенты, назначенные только этой группе, потеряют аудиторию.</p> : <>
      <label>Название<input required maxLength={80} value={draft.name} disabled={busy}
        onChange={event => setDraft({...draft, name: event.target.value})}/></label>
      <fieldset className="audience-options" disabled={busy}>
        <legend>Участники · {draft.members.length}</legend>
        <input type="search" aria-label="Поиск участников" placeholder="Поиск по логину"
          value={search} onChange={event => setSearch(event.target.value)}/>
        <div className="access-checkbox-list">
          {members?.map(user => <label key={user.id}>
            <input type="checkbox" checked={draft.members.includes(user.id)} onChange={event => setDraft({...draft,
              members: event.target.checked ? [...draft.members, user.id] : draft.members.filter(id => id !== user.id)})}/>
            {user.username}{!!user.disabled && ' · заблокирован'}
          </label>)}
          {!members?.length && <p className="muted">Пользователи не найдены.</p>}
        </div>
      </fieldset>
      <details className="admin-budget user-models">
        <summary>Доступные модели · {choice.limited ? choice.selection.size : 'Все'}</summary>
        <ModelFields data={data} choice={choice} busy={busy} group/>
      </details>
    </>}
    <div className="button-row">
      <button className={'button ' + (removing ? 'secondary' : 'primary')} disabled={busy || invalid}>
        {removing ? 'Удалить группу' : 'Сохранить группу'}
      </button>
      {draft.id && !removing && <button className="button secondary" type="button" disabled={busy}
        onClick={() => setRemoving(true)}>Удалить…</button>}
      <button className="button secondary" type="button" disabled={busy}
        onClick={() => removing ? setRemoving(false) : close()}>Отмена</button>
    </div>
  </form>;
}
