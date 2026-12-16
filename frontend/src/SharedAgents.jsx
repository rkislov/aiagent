import React, {useEffect, useRef, useState} from 'react';
import {Globe2, LockKeyhole, UsersRound, X} from 'lucide-react';

function audienceMode(ids) {
  return ids == null ? 'all' : ids.length ? 'groups' : 'off';
}

function Audience({mode, ids, groups, onMode, onIds, busy}) {
  return <fieldset className="audience-options" disabled={busy}>
    <legend>Доступ к агенту</legend>
    {[['all', 'Все пользователи'], ['groups', 'Выбранные группы'], ['off', 'Отключён']].map(([value, name]) =>
      <label key={value}><input type="radio" name="audience" checked={mode === value} onChange={() => onMode(value)}/>{name}</label>)}
    {mode === 'groups' && <div className="access-checkbox-list">
      {groups?.map(group => <label key={group.id}>
        <input type="checkbox" checked={ids.includes(group.id)} onChange={event => onIds(event.target.checked
          ? [...ids, group.id] : ids.filter(id => id !== group.id))}/>{group.name}
      </label>)}
      {!groups?.length && <p className="muted">Создайте группу в разделе «Пользователи».</p>}
    </div>}
  </fieldset>;
}

export default function SharedAgents({api, refresh, notify, reportError, agents, onUse, admin}) {
  const [shared, setShared] = useState([]);
  const [groups, setGroups] = useState(null);
  const [selected, setSelected] = useState('');
  const [version,setVersion]=useState(null);
  useEffect(()=>{
    if(!selected)return;
    const controller=new AbortController();
    api('/agents/'+selected+'/versions',{signal:controller.signal})
      .then(data=>{if(!controller.signal.aborted)setVersion(data.current);})
      .catch(e=>{if(!controller.signal.aborted)reportError(e);});
    return ()=>controller.abort();
  },[selected]);
  const [draft, setDraft] = useState(null);
  const [mode, setMode] = useState('all');
  const [ids, setIds] = useState([]);
  const [publication, setPublication] = useState(null);
  const [busy, setBusy] = useState(false);
  const dialog = useRef(null);
  const load = () => api('/shared-agents').then(setShared);
  useEffect(() => {
    load().catch(reportError);
    if (admin) api('/user-groups').then(setGroups).catch(reportError);
  }, [admin]);
  useEffect(() => {
    if (draft && !dialog.current.open) dialog.current.showModal();
    if (!draft && dialog.current.open) dialog.current.close();
  }, [draft]);

  function open(row) {
    setPublication({mode, ids});
    setDraft(row);
    setMode(audienceMode(row.group_ids));
    setIds(row.group_ids?.filter(id => groups?.some(group => group.id === id)) || []);
  }

  function closeAudience() {
    setDraft(null);
    if (publication) {
      setMode(publication.mode);
      setIds(publication.ids);
    }
    setPublication(null);
  }

  async function save(event, row) {
    event.preventDefault();
    setBusy(true);
    try {
      const group_ids = mode === 'all' ? null : mode === 'off' ? [] : ids;
      const body = row ? {group_ids} : {name: selected, expected:version, ...(admin ? {group_ids} : {})};
      await api(row ? '/shared-agents/' + row.id + '/audience' : '/shared-agents',
        {method: row ? 'PUT' : 'POST', body: JSON.stringify(body)});
      if (row) closeAudience();
      else {
        setSelected('');
        setMode('all');
        setIds([]);
      }
      await load();
      await refresh();
      notify(row ? 'Доступ к агенту обновлён' : 'Публикация сохранена');
    } catch (e) {
      reportError(e);
    } finally {
      setBusy(false);
    }
  }

  async function unpublish(id) {
    setBusy(true);
    try {
      await api('/shared-agents/' + id, {method: 'DELETE'});
      await load();
      await refresh();
      notify('Агент снят с публикации');
    } catch (e) {
      reportError(e);
    } finally {
      setBusy(false);
    }
  }

  return <section className="shared-catalog">
    <div><h2>Общие агенты</h2><p className="muted">У каждого пользователя свои диалоги, файлы и подключения.</p></div>
    {!shared.length && <p className="muted">В каталоге пока нет доступных агентов.</p>}
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">{shared.map(row => {
      const names = groups?.filter(group => row.group_ids?.includes(group.id)).map(group => group.name) || [];
      const disabled = row.can_manage && row.restricted && (!row.group_ids?.length || groups && !names.length);
      return <article className="panel floating-tile" key={row.id}>
        <span className="visibility-badge">{disabled ? <LockKeyhole size={14}/> : row.restricted ? <UsersRound size={14}/> : <Globe2 size={14}/>}
          {disabled ? 'Доступ отключён' : row.restricted ? names.join(' · ') || 'Доступ по группам' : 'Доступен всем'}
        </span>
        <h3>{row.original_name.replaceAll('_', ' ')}{row.version&&<small> · v{row.version}</small>}</h3>
        <p className="muted">{row.agent.instructions.slice(0, 180)}{row.agent.instructions.length > 180 && '…'}</p>
        <div className="button-row">
          {row.can_use && <button className="button primary" disabled={busy} onClick={async () => {
            try { await refresh(); onUse(row.id); } catch (e) { reportError(e); }
          }}>Подключить к чату</button>}
          {admin && <button className="button secondary" disabled={busy || !groups}
            onClick={() => open(row)} aria-haspopup="dialog">Настроить доступ</button>}
          {row.can_manage && <button className="button secondary" disabled={busy} onClick={() => unpublish(row.id)}>Снять публикацию</button>}
        </div>
      </article>;
    })}</div>
    {admin && <details className="panel">
      <summary>Опубликовать личного агента</summary>
      <p className="muted">Выбранной аудитории будут доступны инструкции, имя модели и встроенные навыки агента.</p>
      <form className="shared-publication" onSubmit={event => save(event, null)}>
        <label htmlFor="shared-agent-source">Личный агент</label>
        <select id="shared-agent-source" required value={selected} onChange={event => {
          const name = event.target.value;
          const previous = shared.find(row => row.original_name === name && row.is_owner);
          setVersion(null);setSelected(name);
          setMode(audienceMode(previous?.group_ids));
          setIds(previous?.group_ids?.filter(id => groups?.some(group => group.id === id)) || []);
        }}><option value="">Выберите агента</option>
          {agents.map(agent => <option key={agent.name} value={agent.name}>{agent.name}</option>)}
        </select>
        {admin && !draft && <Audience mode={mode} ids={ids} groups={groups} onMode={setMode} onIds={setIds} busy={busy || !groups}/>}
        <button className="button primary" disabled={busy || !selected || !version || (admin && (!groups || mode === 'groups' && !ids.length))}>Опубликовать{selected&&version?' версию '+version:''}</button>
      </form>
    </details>}
    <dialog className="account-editor floating-tile" ref={dialog} aria-labelledby="access-title"
      onCancel={event => {event.preventDefault(); if (!busy) closeAudience();}}>
      {draft && <form onSubmit={event => save(event, draft)}>
        <div className="account-editor-heading flex items-start justify-between gap-3">
          <h2 id="access-title">{draft.original_name.replaceAll('_', ' ')}</h2>
          <button type="button" className="icon-button" disabled={busy} aria-label="Закрыть" onClick={closeAudience}><X size={18}/></button>
        </div>
        <Audience mode={mode} ids={ids} groups={groups} onMode={setMode} onIds={setIds} busy={busy}/>
        <div className="button-row"><button className="button primary" disabled={busy || mode === 'groups' && !ids.length}>Сохранить доступ</button>
          <button type="button" className="button secondary" disabled={busy} onClick={closeAudience}>Отмена</button></div>
      </form>}
    </dialog>
  </section>;
}
