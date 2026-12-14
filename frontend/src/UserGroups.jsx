import React, {useEffect, useRef, useState} from 'react';
import {Plus, UsersRound, X} from 'lucide-react';
import Progress from './Progress';

export default function UserGroups({api, users, groups, reload, notify}) {
  const [draft, setDraft] = useState(null);
  const [filter, setFilter] = useState('');
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const dialog = useRef(null);

  useEffect(() => {
    if (draft && !dialog.current.open) dialog.current.showModal();
    if (!draft && dialog.current.open) dialog.current.close();
  }, [draft]);

  function edit(group) {
    setError('');
    setSearch('');
    setRemoving(false);
    setDraft(group);
  }

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const path = '/user-groups' + (draft.id ? '/' + draft.id : '');
      await api(path, {method: removing ? 'DELETE' : draft.id ? 'PUT' : 'POST',
        ...(removing ? {} : {body: JSON.stringify({name: draft.name, members: draft.members})})});
      await reload();
      notify(removing ? 'Группа удалена' : 'Группа сохранена');
      edit(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const visible = groups?.filter(group => group.name.toLowerCase().includes(filter.trim().toLowerCase()));
  const members = users?.filter(user => user.username.includes(search.trim().toLowerCase()));
  return <section className="panel floating-tile">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2>Группы доступа</h2><p className="muted">Назначайте общих агентов одной или нескольким группам.</p></div>
      <button className="button primary" disabled={!users || !groups}
        onClick={() => edit({name: '', members: []})}><Plus size={16}/>Создать группу</button>
    </div>
    {!groups ? <Progress label="Загружаются группы"/> : <>
      {groups.length > 0 && <input type="search" aria-label="Поиск групп" placeholder="Поиск групп"
        value={filter} onChange={event => setFilter(event.target.value)}/>}
      {visible.length ? <ul className="access-group-list">{visible.map(group => <li key={group.id}>
        <UsersRound size={19} aria-hidden="true"/>
        <div><strong>{group.name}</strong><p className="muted">Участников: {group.members.length}</p></div>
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
        <form onSubmit={save}>
          {removing ? <p>Пользователи останутся в платформе. Агенты, назначенные только группе «{draft.name}», потеряют аудиторию.</p> : <>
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
                  {user.username}{user.disabled && ' · заблокирован'}
                </label>)}
                {!members?.length && <p className="muted">Пользователи не найдены.</p>}
              </div>
            </fieldset>
          </>}
          <div className="button-row">
            <button className={'button ' + (removing ? 'secondary' : 'primary')} disabled={busy}>
              {removing ? 'Удалить группу' : 'Сохранить группу'}
            </button>
            {draft.id && !removing && <button className="button secondary" type="button" disabled={busy}
              onClick={() => setRemoving(true)}>Удалить…</button>}
            <button className="button secondary" type="button" disabled={busy}
              onClick={() => removing ? setRemoving(false) : edit(null)}>Отмена</button>
          </div>
        </form>
        {busy && <Progress label="Обновляется группа"/>}
      </>}
    </dialog>
  </section>;
}
