import React, {useEffect, useMemo, useRef, useState} from 'react';
import {ArrowLeft, ArrowUpLeft, Check, ChevronDown, Columns2, GitBranch, MessageSquare, Search, X} from 'lucide-react';
import Markdown from './Markdown';
import {branchKey, branchRows} from './branch-tree';
import ArtifactViewer from './ArtifactViewer';
import {detectArtifacts, stripOuterFence} from './artifact-content';

function Dialog({title, onClose, onBack, wide, tree, saving, children}) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    node.showModal();
    const name = node.querySelector('input[name=branchName]');
    name?.focus();
    name?.select();
    return () => node.close();
  }, []);
  return <dialog className={'fork-dialog'+(wide?' fork-wide':tree?' fork-tree':'')} ref={ref} aria-label={title}
    onCancel={e=>{e.preventDefault();if(!saving)(onBack||onClose)();}}>
    <header>{onBack?<button type="button" aria-label="Назад к веткам" onClick={onBack}><ArrowLeft size={18}/></button>:
      wide?<Columns2 size={19}/>:<GitBranch size={19}/>}<h2>{title}</h2>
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
  const [name,setName] = useState(('Ветка · '+(title || 'Новый диалог').replace(/^(?:Ветка · )+/,'')).slice(0,100));
  const [mode,setMode] = useState('through');
  const [key] = useState(()=>crypto.randomUUID().replaceAll('-',''));
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState('');
  async function submit(e) {
    e.preventDefault();
    if(saving || !name.trim())return;
    setSaving(true);
    setError('');
    try {
      const item = await create({session_id:session,agent,message_id:message.messageId,new_session_id:key,title:name.trim(),mode});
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
      <fieldset className="fork-mode" disabled={saving}>
        <legend>Что перенести</legend>
        <label><input type="radio" name="branchMode" checked={mode==='through'} onChange={()=>setMode('through')}/>
          Переписку до этого сообщения включительно</label>
        <label><input type="radio" name="branchMode" checked={mode==='message'} onChange={()=>setMode('message')}/>
          Только это сообщение</label>
      </fieldset>
      <p className="fork-hint">Скопируем только текст. Файлы, подключения и разрешения останутся в исходном диалоге.</p>
      <label>Название ветки<input name="branchName" required maxLength={100} value={name} disabled={saving} onChange={e=>setName(e.target.value)}/></label>
      {error&&<p role="alert">{error}</p>}
      <footer>
        <button type="button" className="button secondary" onClick={onClose} disabled={saving}>Отмена</button>
        <button type="submit" className="button primary" disabled={saving||!name.trim()}>{saving?'Создаю…':'Создать ветку'}</button>
      </footer>
    </form>
  </Dialog>;
}

function ComparedAnswer({text}) {
  const parts=useMemo(()=>detectArtifacts(text),[text]);
  const [view,setView]=useState(()=>parts.length===1 && parts[0].content===stripOuterFence(text)?0:-1);
  return <>
    {!!parts.length&&<select className="fork-display" aria-label="Что показать в ответе"
      value={view} onChange={event=>setView(Number(event.target.value))}>
      <option value="-1">Ответ целиком</option>
      {parts.map((part,i)=><option key={i} value={i}>Артефакт · {part.title}</option>)}
    </select>}
    {view===-1?<Markdown text={text}/>:<ArtifactViewer key={view} {...parts[view]}/>}
  </>;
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
      {answers.length?<ComparedAnswer text={answers[index].text}/>:<p>{latest?
        'Напишите в этой ветке, чтобы сравнить новый ответ с исходным.':'После выбранного сообщения ещё нет ответа.'}</p>}
    </div>
  </section>;
}

function loadHistory(api, path, body, accept, fail) {
  const controller = new AbortController();
  const {signal} = controller;
  api('/dialog-history/'+path, {method:'POST', body:JSON.stringify(body), signal, cache:'no-store'})
    .then(data=>{if(!signal.aborted)accept(data);})
    .catch(e=>{if(!signal.aborted)fail(e.message);});
  return ()=>controller.abort();
}

function Comparison({api, session, agent, title, other, parent, onBack, onClose}) {
  const [data,setData] = useState(null);
  const [error,setError] = useState('');
  useEffect(()=>loadHistory(api, 'compare', {
    current:{session_id:session,agent},
    other:{session_id:other.id,agent:other.scope==='agent'?other.agent:null},
  }, setData, setError),[api,session,agent,other]);
  return <Dialog title="Сравнить ответы" onClose={onClose} onBack={onBack} wide>
    {error?<p role="alert">{error}</p>:data?<div className="fork-columns">
      <AnswerPane title={parent?'Исходный диалог':'Выбранный диалог'} name={other.title} answers={data.original} latest={!parent}/>
      <AnswerPane title="Текущий диалог" name={title} answers={data.branch} latest/>
    </div>:<p role="status">Загружаю ответы…</p>}
  </Dialog>;
}

const time = new Intl.DateTimeFormat('ru-RU', {day:'numeric', month:'short',hour:'2-digit',minute:'2-digit'});

function BranchTree({api, session, agent, title, disabled, onClose, onOpen, links}) {
  const [tree,setTree] = useState(null);
  const [error,setError] = useState('');
  const [query,setQuery] = useState('');
  const [other,setOther] = useState(null);
  const current = branchKey(session,agent);
  const rows = useMemo(()=>branchRows(tree||[],query),[tree,query]);
  const position = useRef(null);
  useEffect(()=>loadHistory(api,'tree',{session_id:session,agent},setTree,setError),[api,session,agent]);
  useEffect(()=>{
    if(!other && !query)position.current?.scrollIntoView({block:'nearest'});
  },[tree,other,query]);
  if(other)return <Comparison {...{api,session,agent,title,other,onClose}} onBack={()=>setOther(null)}
    parent={other.id===links.parent?.id && other.scope===links.parent?.scope}/>;
  return <Dialog title="Ветки диалога" onClose={onClose} tree>
    {error?<p role="alert">{error}</p>:!tree?<p role="status">Загружаю ветки…</p>:<>
      {tree.length>6&&<div className="fork-search"><Search size={16}/>
        <input type="search" aria-label="Поиск по названию ветки" placeholder="Найти по названию"
          value={query} onChange={event=>setQuery(event.target.value)}/>
      </div>}
      {!rows.length?<p role="status">По этому названию ничего не найдено.</p>:<ul className="fork-list">
        {rows.map(node=>{
          const active = node.key===current;
          const timing = Date.parse(node.created);
          const compareLabel = 'Сравнить «'+node.title+'» с текущим диалогом';
          return <li key={node.key} style={{'--branch-depth':Math.min(node.depth,6)}}
            className={node.depth?'fork-child':''} ref={active?position:null}>
            <div className="fork-row" aria-current={active?'page':undefined}>
              <button type="button" className="fork-entry" disabled={active||disabled} title={node.title}
                onClick={()=>{onClose();onOpen(node);}}>
                {node.depth?<GitBranch size={16}/>:<MessageSquare size={16}/>}
                <span><strong>{node.title}</strong><small>
                  {node.depth?(node.mode==='message'?'Одно сообщение':'Ветка'):'Начало'}
                  {Number.isFinite(timing)&&' · '+time.format(timing)}
                  {node.archived_at&&' · В архиве'}
                </small></span>
              </button>
              {active?<span className="fork-current"><Check size={15}/>Открыт</span>:
                <button type="button" aria-label={compareLabel} title={compareLabel} className="fork-compare"
                  onClick={()=>setOther(node)}><Columns2 size={16}/><span>Сравнить</span></button>}
            </div>
          </li>;
        })}
      </ul>}
    </>}
  </Dialog>;
}

export function BranchBar({links, title, session, agent, api, onOpen, disabled}) {
  const [view,setView] = useState('');
  const {parent} = links;
  const onClose = ()=>setView('');
  return <nav className="fork-bar fork-tools" aria-label="Ветки диалога">
    {parent&&<button type="button" disabled={disabled} onClick={()=>onOpen(parent)}
      aria-label="Исходный диалог" title={'Исходный диалог · '+parent.title}><ArrowUpLeft size={16}/></button>}
    <button type="button" className="fork-trigger" disabled={disabled} aria-haspopup="dialog"
      aria-label="Ветки диалога" title="Открыть дерево диалога" onClick={()=>setView('tree')}>
      <GitBranch size={16}/>Ветки<span>{title}</span><ChevronDown size={14}/></button>
    {parent&&<button type="button" disabled={disabled} onClick={()=>setView('compare')}
      aria-label="Сравнить ответы" title="Сравнить с исходным диалогом">
      <Columns2 size={15}/><span>Сравнить ответы</span></button>}
    {view==='tree'&&<BranchTree {...{api,session,agent,title,links,disabled,onOpen,onClose}}/>}
    {view==='compare'&&parent&&<Comparison {...{api,session,agent,title,onClose}} other={parent} parent/>}
  </nav>;
}
