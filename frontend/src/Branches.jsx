import React, {useEffect, useRef, useState} from 'react';
import {ArrowUpLeft, Columns2, GitBranch, X} from 'lucide-react';
import Markdown from './Markdown';

function Dialog({title, onClose, wide, saving, children}) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    node.showModal();
    node.querySelector('input')?.select();
    return () => node.close();
  }, []);
  return <dialog className={'fork-dialog'+(wide?' fork-wide':'')} ref={ref} aria-label={title}
    onCancel={e=>{e.preventDefault();if(!saving)onClose();}}>
    <header>{wide?<Columns2 size={19}/>:<GitBranch size={19}/>}<h2>{title}</h2>
      <button type="button" disabled={saving} aria-label="Закрыть" onClick={onClose}><X size={18}/></button>
    </header>
    {children}
  </dialog>;
}

function excerpt(text) {
  return text?.slice(0,320).replace(/^\s*(?:#{1,6}|>)\s+/gm,'')
    .replace(/!?\[([^\]]*)\]\([^)]+\)/g,'$1').replace(/\*\*|__|`/g,'').trim();
}

export function ForkDialog({message, session, agent, title, create, onClose, onCreated}) {
  const [name,setName] = useState(('Ветка · '+(title || 'Новый диалог')).slice(0,100));
  const [key] = useState(()=>crypto.randomUUID().replaceAll('-',''));
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState('');
  async function submit(e) {
    e.preventDefault();
    if(saving || !name.trim())return;
    setSaving(true);
    setError('');
    try {
      const item = await create({session_id:session,agent,message_id:message.messageId,new_session_id:key,title:name.trim()});
      await onCreated(item);
      onClose();
    } catch(e) {
      setError(e.message);
      setSaving(false);
    }
  }
  return <Dialog title="Новая ветка" onClose={onClose} saving={saving}>
    <form onSubmit={submit}>
      <blockquote><span>{excerpt(message.text)||'Сообщение с вложением'}</span></blockquote>
      <p>Скопируем переписку до этого сообщения включительно. Файлы, подключения и разрешения останутся в исходном диалоге.</p>
      <label>Название ветки<input required maxLength={100} value={name} disabled={saving} onChange={e=>setName(e.target.value)}/></label>
      {error&&<p role="alert">{error}</p>}
      <footer>
        <button type="button" className="button secondary" onClick={onClose} disabled={saving}>Отмена</button>
        <button type="submit" className="button primary" disabled={saving||!name.trim()}>{saving?'Создаю…':'Создать ветку'}</button>
      </footer>
    </form>
  </Dialog>;
}

function AnswerPane({title, name, answers, latest=false}) {
  const [index,setIndex] = useState(latest?answers.length-1:0);
  return <section>
    <div className="fork-column">
      <strong>{title}</strong><span title={name}>{name}</span>
      {answers.length>1&&<select aria-label={'Ответы · '+title} value={index} onChange={e=>setIndex(Number(e.target.value))}>
        {answers.map((a,i)=><option key={a.id} value={i}>Ответ {i+1} · {excerpt(a.text)?.slice(0,55)}</option>)}
      </select>}
    </div>
    <div key={index} className="fork-text" tabIndex={0}>
      {answers.length?<Markdown text={answers[index].text}/>:<p>{latest?
        'Напишите в этой ветке, чтобы сравнить новый ответ с исходным.':'После выбранного сообщения ещё нет ответа.'}</p>}
    </div>
  </section>;
}

function Comparison({api, session, title, parent, onClose}) {
  const [data,setData] = useState(null);
  const [error,setError] = useState('');
  useEffect(()=>{
    const controller = new AbortController();
    api('/conversations/'+session+'/compare',{signal:controller.signal,cache:'no-store'})
      .then(setData).catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[api,session]);
  return <Dialog title="Сравнить ответы" onClose={onClose} wide>
    {error?<p role="alert">{error}</p>:data?<div className="fork-columns">
      <AnswerPane title="Исходный диалог" name={parent.title} answers={data.original}/>
      <AnswerPane title="Текущая ветка" name={title} answers={data.branch} latest/>
    </div>:<p role="status">Загружаю ответы…</p>}
  </Dialog>;
}

export function BranchBar({links, title, session, api, onOpen, disabled}) {
  const [compare,setCompare] = useState(false);
  const {parent,children} = links;
  return <nav className="fork-bar" aria-label="Ветки диалога">
    <GitBranch size={16}/>
    {parent&&<button type="button" disabled={disabled} onClick={()=>onOpen(parent)} title={parent.title}>
      <ArrowUpLeft size={15}/>Исходный диалог</button>}
    {!!children.length&&<select value="" aria-label="Открыть ветку" disabled={disabled} onChange={e=>{
      const item=children.find(row=>row.id===e.target.value);
      if(item)onOpen({...item,scope:'conversation'});
    }}>
      <option disabled value="">Ветки · {children.length}</option>
      {children.map(row=><option key={row.id} value={row.id}>{row.title}{row.archived_at?' · В архиве':''}</option>)}
    </select>}
    {parent&&<button type="button" disabled={disabled} onClick={()=>setCompare(true)}>
      <Columns2 size={15}/>Сравнить ответы</button>}
    {compare&&<Comparison {...{api,session,title,parent}} onClose={()=>setCompare(false)}/>}
  </nav>;
}
