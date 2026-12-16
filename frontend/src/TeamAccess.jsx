import React, {useEffect, useRef, useState} from 'react';
import {FileText, Users, X} from 'lucide-react';

export function useTeam(api, kind, reportError) {
  const [catalog,setCatalog]=useState({groups:[],owned:{},shared:[]});
  const [draft,setDraft]=useState(null);
  useEffect(()=>{
    const controller=new AbortController();
    api('/team/'+kind,{signal:controller.signal,cache:'no-store'}).then(setCatalog)
      .catch(e=>{if(!controller.signal.aborted)reportError(e);});
    return ()=>controller.abort();
  },[kind]);
  async function share(row){
    try{
      const key=kind==='projects'?row.id:row.name;
      const previous=catalog.owned[key];
      const history=kind==='guides'?await api('/guides/'+key+'/versions'):null;
      setDraft({key,previous,version:history?String(history.current):row.revision,
        title:row.title||row.name,text:history?history.definition.instructions:row.instructions});
    }catch(e){reportError(e);}
  }
  async function publish(ids){
    const {key,version,previous}=draft;
    const grant=await api('/team/'+kind+'/'+key,{method:'PUT',body:JSON.stringify({
      version,revision:previous?.revision,group_ids:ids,
    })});
    setCatalog(old=>({...old,owned:{...old.owned,[key]:grant}}));
    setDraft(null);
  }
  const access=row=>{
    const published=catalog.owned[row.id||row.name];
    if(!catalog.groups.length&&!published)return null;
    return <button className="studio-link team-link" type="button" onClick={()=>share(row)}>
      <Users size={15}/>{published?.group_ids.length?'Доступ · '+published.group_ids.length:'Поделиться'}</button>;
  };
  return {access,shared:catalog.shared,dialog:draft&&<AccessDialog kind={kind} draft={draft}
    groups={catalog.groups} publish={publish} close={()=>setDraft(null)}/>};
}

function AccessDialog({kind,draft,groups,publish,close}){
  const ref=useRef(null);
  const [ids,setIds]=useState(draft.previous?.group_ids||[]);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  useEffect(()=>{ref.current.showModal();},[]);
  async function save(selection){
    setBusy(true);
    try{await publish(selection);}catch(e){setError(e.message);setBusy(false);}
  }
  return <dialog ref={ref} className="quick-actions-dialog prompt-library team-dialog" aria-label="Доступ для групп"
    onCancel={e=>{e.preventDefault();if(!busy)close();}}>
    <div className="studio-row"><h2><Users size={19}/>Доступ для групп</h2>
      <button className="quick-icon-button" aria-label="Закрыть" disabled={busy} onClick={close}><X size={18}/></button></div>
    <form onSubmit={e=>{e.preventDefault();save(ids);}}>
      <div><strong>{draft.title}</strong><output>{draft.text||'Без инструкции'}</output></div>
      <small>{kind==='projects'?'Коллеги увидят название проекта, инструкцию и ваш логин. У каждого останутся свои диалоги, файлы и подключения.':
        'Коллеги увидят ваш логин, описание и текст навыка. Они смогут подключить его к своим агентам. Обновление заменит инструкцию для следующих запусков.'}</small>
      <fieldset className="prompt-groups" disabled={busy}><legend>Кому открыть доступ</legend>
        {groups.map(g=><label key={g.id} className="project-check"><input type="checkbox" checked={ids.includes(g.id)}
          onChange={e=>setIds(e.target.checked?[...ids,g.id]:ids.filter(k=>k!==g.id))}/>{g.name}</label>)}
        {!groups.length&&<small>Нет доступных групп</small>}
      </fieldset>
      {error&&<p role="alert" className="quick-action-error">{error}</p>}
      <div className="studio-row">
        <button className="button primary" disabled={!ids.length||busy}>{draft.previous?'Обновить публикацию':'Опубликовать'}</button>
        {draft.previous&&<button type="button" className="studio-link" disabled={busy} onClick={()=>save([])}>Закрыть доступ всем</button>}
      </div>
    </form>
  </dialog>;
}

export function GuideCards({workspace,api,editGuide,reportError}){
  const team=useTeam(api,'guides',reportError);
  const local=workspace.guides.filter(g=>!g.author);
  return <>{team.dialog}<h2>Мои инструкции</h2><div className="entity-grid studio-guides">
    {local.map(g=><article className="entity-card team-guide" key={g.name}>
      <button type="button" onClick={()=>editGuide(g.name)}><FileText size={19}/><strong>{g.name}</strong>
        <span>{g.description}</span></button>
      <div className="card-footer">{g['always-apply']?'Всегда':'По запросу модели'}{team.access(g)}</div></article>)}
    <button className="studio-empty" onClick={()=>editGuide()}><FileText size={24}/><strong>Создать без кода</strong><small>Написать инструкцию или загрузить SKILL.md</small></button>
  </div>
  {!!team.shared.length&&<><h2>Навыки команды</h2>
    <p className="muted">Чтобы подключить навык, выберите его в конструкторе агента в разделе Markdown.</p>
    <div className="entity-grid studio-guides">{team.shared.map(g=><article key={g.id} className="entity-card team-guide">
      <strong>{g.name} · {g.author}</strong><span>{g.description}</span>
      <details><summary>Инструкция · версия {g.version}</summary><pre>{g.instructions}</pre></details>
    </article>)}</div></>}
  </>;
}
