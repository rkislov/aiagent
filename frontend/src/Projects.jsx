import {useTeam} from './TeamAccess';
import React, {useEffect, useState} from 'react';
import {ArrowLeft, Files, FolderKanban, MessageSquare, Pencil, Plus, Trash2} from 'lucide-react';

export default function Projects({api, agents, folders, reportError, onStart, onOpen, onFiles, onUpdate, onFolders}) {
  const team=useTeam(api,'projects',reportError);
  const [list,setList]=useState(null), [edit,setEdit]=useState(null), [query,setQuery]=useState('');
  const [busy,setBusy]=useState(false);
  async function reload(){setList(await api('/projects'));}
  useEffect(()=>{reload().catch(reportError);},[]);
  const change=patch=>setEdit(item=>({...item,...patch}));
  function configure(row){
    const {id,revision,title,instructions,agent,folders}=row;
    setEdit({id,revision,title,instructions,agent,folders});
  }
  async function save(event){
    event.preventDefault();
    const {id,...body}=edit;
    setBusy(true);
    try {
      const row=await api('/projects'+(id?'/'+id:''),{method:id?'PUT':'POST',body:JSON.stringify(body)});
      setEdit(null);setQuery('');onUpdate(id,row);await reload();
    } catch(e){reportError(e);}finally{setBusy(false);}
  }
  async function remove(row){
    if(!confirm('Удалить проект «'+row.title+'»? Доступ групп закроется. Диалоги и документы сохранятся. Папки будут отключены от диалогов.'))return;
    setBusy(true);
    try {
      await api('/projects/'+row.id+'?revision='+row.revision,{method:'DELETE'});
      onUpdate(row.id,null);await reload();
    }catch(e){reportError(e);}finally{setBusy(false);}
  }
  const visible=(list||[]).filter(row=>(row.title+' '+(row.author||'')).toLowerCase().includes(query.trim().toLowerCase()));
  const available=new Set(agents.map(a=>a.name));
  const folderNames=new Map(folders.map(f=>[f.id,f.name]));
  const choices=edit?[...folders,...edit.folders.filter(id=>!folderNames.has(id)).map(id=>({id,name:'Недоступная папка · снимите отметку'}))]:[];
  return <section className="studio project-page">
    {team.dialog}
    <div className="studio-row studio-heading">
      <div className="studio-id"><span><FolderKanban/></span><div>
        <h1>{edit?(edit.id?'Настройки проекта':'Новый проект'):'Мои проекты'}</h1>
        <small>Свои инструкции, умные папки и диалоги для каждой задачи</small>
      </div></div>
      {edit?<button className="studio-link" disabled={busy} onClick={()=>setEdit(null)}><ArrowLeft size={16}/>К проектам</button>:
        <button className="button primary" disabled={busy} onClick={()=>configure({title:'',agent:null,instructions:'',folders:[]})}><Plus size={16}/>Создать проект</button>}
    </div>
    {edit?<form className="studio-grid" onSubmit={save}>
      <section className="studio-card">
        <label>Название проекта<input required autoFocus maxLength={100} value={edit.title} placeholder="Например, договор поставки" onChange={e=>change({title:e.target.value})}/></label>
        <label>Инструкции проекта<textarea rows={8} maxLength={12000} value={edit.instructions} placeholder="Представляем покупателя. Для каждого замечания указывай пункт договора." onChange={e=>change({instructions:e.target.value})}/></label>
        <small>Эти инструкции получит модель в обычных диалогах проекта. Приватный режим работает отдельно.</small>
        <label>Агент для новых диалогов<select value={edit.agent||''} onChange={e=>change({agent:e.target.value||null})}>
          <option value="">Обычный чат</option>
          {edit.agent&&!available.has(edit.agent)&&<option value={edit.agent}>Агент недоступен</option>}
          {agents.map(a=><option key={a.name} value={a.name}>{a.display_name}</option>)}
        </select></label>
        <button className="button primary" disabled={busy||!edit.title.trim()}>Сохранить проект</button>
      </section>
      <section className="studio-card"><h2>Умные папки · {edit.folders.length} из 10</h2>
        <small>Новые диалоги откроются с выбранными папками. В каждом диалоге можно отключить лишние.</small>
        {!choices.length&&<p>Папок пока нет. Их можно добавить после сохранения проекта.</p>}
        {choices.map(f=><label key={f.id} className="project-check"><input type="checkbox" checked={edit.folders.includes(f.id)}
          disabled={edit.folders.length>=10&&!edit.folders.includes(f.id)}
          onChange={e=>change({folders:e.target.checked?[...edit.folders,f.id]:edit.folders.filter(id=>id!==f.id)})}/>{f.name}</label>)}
      </section>
    </form>:<>
      {!!list?.length&&<input className="project-search" type="search" aria-label="Найти проект" placeholder="Название или автор" value={query} onChange={e=>setQuery(e.target.value)}/>}
      {list&&!visible.length&&<div className="studio-card"><h2>{list.length?'Ничего не найдено':'Соберите материалы по одному делу'}</h2>
        {!list.length&&<><small>Создайте проект и выберите папки с документами. В каждом новом диалоге агент будет учитывать инструкцию проекта.</small>
          <button className="studio-link" onClick={onFolders}>Открыть умные папки</button></>}</div>}
      {!list&&<p>Загружаю проекты…</p>}
      <div className="project-grid">{visible.map(row=>{
        const invalid=(row.agent&&!available.has(row.agent))||row.folders.some(id=>!folderNames.has(id));
        return <article className="studio-card" key={row.id}>
          <div className="studio-row"><h2><FolderKanban size={20}/>{row.title}</h2>{row.author?<small className="team-author">От {row.author}</small>:<div>
            <button title="Настройки проекта" className="quick-icon-button" disabled={busy} onClick={()=>configure(row)}><Pencil size={16}/></button>
            <button title="Удалить проект" className="quick-icon-button" disabled={busy} onClick={()=>remove(row)}><Trash2 size={16}/></button>
          </div>}</div>
          {invalid?<small>Агент или папка недоступны. Проверьте настройки проекта.</small>:<small>{[agents.find(a=>a.name===row.agent)?.display_name||'Обычный чат',...row.folders.map(id=>folderNames.get(id))].join(' · ')}</small>}
          {row.instructions&&<details className="team-instruction"><summary>Инструкция проекта</summary><p>{row.instructions}</p></details>}
          <div className="project-shortcuts">
            <button className="button secondary" onClick={()=>onStart(row)} disabled={busy||invalid}><Plus size={16}/>Новый диалог в проекте</button>
            {!row.author&&team.access(row)}
            <button className="studio-link" onClick={()=>onFiles(row)}><Files size={16}/>Файлы проекта</button>
          </div>
          <details open={!!row.dialogs.length}><summary>Диалоги · {row.dialogs.length}</summary>
            {row.dialogs.map(d=><button key={d.id} className="project-dialog" disabled={busy} onClick={()=>onOpen(d)}>
              <MessageSquare size={15}/><span>{d.archived_at?'Архив · ':''}{d.title}</span></button>)}</details>
        </article>;
      })}</div>
    </>}
  </section>;
}
