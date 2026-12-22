import React, {useCallback, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {Check, Copy, Download, Eye, Loader2, Maximize2, Minimize2, PencilLine, RotateCcw, Save, Sparkles, Square, Trash2, X} from 'lucide-react';
import ArtifactViewer from './ArtifactViewer';
import {ARTIFACT_NAMES, ARTIFACT_MAX, stripOuterFence} from './artifact-content';
import {artifactIcons} from './ArtifactIcons';
import {artifactTask, sourceFileName} from './artifact-library';

function download(title,kind,text) {
  const blob=new Blob([text],{type:'text/plain;charset=utf-8'});
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);
  link.download=sourceFileName(title,kind);
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}

function IconButton({label,children,...props}) {
  return <button type="button" aria-label={label} title={label} {...props}>{children}</button>;
}

const formatDate = new Intl.DateTimeFormat('ru',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});

export default function ArtifactPanel({api,library,initial,open,onClose,editorGuard,notify,busy,onRewrite,onStop}) {
  const panel=useRef(null), prompt=useRef(null);
  const [base,setBase]=useState(initial);
  const [title,setTitle]=useState(initial.title);
  const [kind,setKind]=useState(initial.kind);
  const [body,setBody]=useState(initial.content??'');
  const [edit,setEdit]=useState(false);
  const [wide,setWide]=useState(false);
  const [work,setWork]=useState(initial.id?'read':'');
  const [error,setError]=useState('');
  const [ask,setAsk]=useState(false);
  const [task,setTask]=useState('');
  const [proposal,setProposal]=useState(null);
  const changeShape=useCallback(type=>setBody(text=>JSON.stringify({...JSON.parse(text),type},null,2)),[]);
  const current=base.versions?.[0]?.version;
  const previous=!!current&&base.version!==current;
  const changed=base.content!==undefined && (body!==base.content||title!==base.title||kind!==base.kind);
  const dirty=changed||!!proposal||!!task.trim();
  const valid=!!title.trim()&&!!body.trim()&&body.length<=ARTIFACT_MAX;
  const Icon=artifactIcons[kind];
  const visibleText=proposal??body;
  const selected=base.id||initial.key;
  const options=library.items.some(item=>item.key===selected)?library.items:[initial,...library.items];
  const checkpoint=()=>work==='save'||work==='delete'?false:!dirty||window.confirm('Закрыть артефакт без сохранения изменений?');

  useLayoutEffect(()=>{
    editorGuard.current=checkpoint;
    return ()=>{editorGuard.current=null;};
  });
  useEffect(()=>{
    if(!dirty&&!['save','delete'].includes(work))return;
    function protect(e){e.preventDefault();e.returnValue=true;}
    window.addEventListener('beforeunload',protect);
    return ()=>window.removeEventListener('beforeunload',protect);
  },[dirty,work]);
  useEffect(()=>{
    panel.current.focus({preventScroll:true});
    if(!initial.id)return;
    const controller=new AbortController();
    loadVersion(null,controller.signal);
    return ()=>controller.abort();
  },[]);
  useEffect(()=>{if(ask)prompt.current?.focus();},[ask]);

  function reset(row) {
    setBase(row);setTitle(row.title);setBody(row.content);setKind(row.kind);
    setProposal(null);setTask('');setAsk(false);setEdit(false);setError('');
  }
  async function loadVersion(version,signal) {
    if(version&&!checkpoint())return;
    setWork('read');setError('');
    try {
      const row=await api(library.path+'/'+base.id+(version?'?version='+version:''),{signal,cache:'no-store'});
      if(!signal?.aborted)reset(row);
    } catch(e) {if(!signal?.aborted)setError(e.message);}
    finally{if(!signal?.aborted)setWork('');}
  }
  async function save() {
    if(work||!valid||proposal)return;
    setError('');setWork('save');
    const data={title:title.trim(),content:body};
    try {
      const row=await api(library.path+(base.id?'/'+base.id:''),{
        method:base.id?'PUT':'POST',body:JSON.stringify(base.id?{...data,base_version:current}:
          {...data,kind,message_id:base.message_id,block_index:base.block_index}),
      });
      reset(row);library.update(row.id,row);
      notify('Артефакт сохранён · Версия '+row.version);
    }catch(e){setError(e.message);}
    finally{setWork('');}
  }
  async function remove() {
    if(work||!confirm('Удалить все версии артефакта «'+base.title+'»? Исходный ответ останется в чате.'))return;
    setWork('delete');setError('');
    try {
      await api(library.path+'/'+base.id+'?base_version='+current,{method:'DELETE'});
      library.update(base.id,null);
      onClose();notify('Артефакт удалён');
    }catch(e){setError(e.message);setWork('');}
  }
  async function propose(event) {
    event.preventDefault();
    if(work||!task.trim()||!body.trim()||busy||!onRewrite)return;
    const text=artifactTask(task,body);
    if(text.length>100000){setError('Сократите исходник или задание. Вместе они должны занимать до 100 000 символов.');return;}
    setError('');setWork('ai');
    try {
      const response=await onRewrite(text,kind);
      if(!response?.trim())throw Error('Агент не вернул новую версию. Исходник сохранён в редакторе.');
      const next=stripOuterFence(response);
      if(!next.trim()||next.length>ARTIFACT_MAX)throw Error('Проверьте ответ в чате. Размер исходника должен быть от 1 до 100 000 символов.');
      if(next===body)throw Error('Агент вернул исходник без изменений.');
      setEdit(false);setProposal(next);setAsk(false);
    }catch(e){setError(e.message);}
    finally{setWork('');}
  }
  const close=()=>{if(checkpoint())onClose();};
  const loading=base.content===undefined;
  const disabled=!!work||!!proposal;
  return <aside tabIndex={-1} ref={panel} aria-label="Артефакт" className={'result-panel art-pane'+(wide?' art-wide':'')}
    onKeyDown={e=>{
      if(e.key==='Escape'){
        e.stopPropagation();e.preventDefault();
        if(ask&&!work)setAsk(false);
        else if(wide)setWide(false);
        else close();
      }
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='s'){
        e.preventDefault();if(!loading&&(changed||previous||!base.id))save();
      }
    }}>
    <header>
      <Icon size={18}/>
      {options.length>1?<select aria-label="Артефакты диалога" className="art-switch" title={title} value={selected}
        disabled={!!work} onChange={e=>open(options.find(item=>item.key===e.target.value))}>
        {options.map((item,i)=><option key={item.key} value={item.key}>
          {i+1}. {item.title}{item.version?' · v'+item.version:' · Из ответа'}
        </option>)}
      </select>:<strong title={title}>{title||'Артефакт'}</strong>}
      {!loading&&<>
        <IconButton label="Копировать исходник" onClick={async()=>{
          try{await navigator.clipboard.writeText(visibleText);notify('Исходник скопирован');}
          catch{setError('Браузер заблокировал копирование. Откройте исходник и выделите текст.');}
        }}><Copy size={16}/></IconButton>
        <IconButton label="Скачать исходник" onClick={()=>download(title,kind,visibleText)}><Download size={16}/></IconButton>
      </>}
      <IconButton className="art-expand" label={wide?'Показать чат':'Развернуть артефакт'} onClick={()=>setWide(!wide)}>
        {wide?<Minimize2 size={16}/>:<Maximize2 size={16}/>}
      </IconButton>
      <IconButton label="Закрыть артефакт" disabled={work==='delete'||work==='save'} onClick={close}><X size={18}/></IconButton>
    </header>
    {error&&<div className="art-error" role="alert">{error}
      {loading&&<button type="button" onClick={()=>loadVersion()}>Повторить</button>}</div>}
    {loading?work&&<p role="status">Загружаю артефакт…</p>:<>
      <div className="art-tools">
        <div role="group" aria-label="Режим артефакта">
          <button type="button" aria-pressed={!edit} onClick={()=>setEdit(false)}><Eye size={15}/>Просмотр</button>
          <button type="button" aria-pressed={edit} onClick={()=>setEdit(true)}><PencilLine size={15}/>{proposal?'Исходник':'Изменить'}</button>
        </div>
        {base.id?<select aria-label="История версий" disabled={disabled} value={base.version}
          onChange={e=>loadVersion(Number(e.target.value))}>
          {base.versions.map(row=><option key={row.version} value={row.version}>
            Версия {row.version} · {formatDate.format(new Date(row.created))}
          </option>)}
        </select>:<small>{ARTIFACT_NAMES[kind]} · Из ответа</small>}
      </div>
      {edit?<div className="art-edit">
        {!proposal&&<div>
          <input value={title} aria-label="Название артефакта" placeholder="Название" disabled={disabled} maxLength={120}
            onChange={e=>setTitle(e.target.value)}/>
          {!base.id&&<select aria-label="Формат артефакта" value={kind} disabled={disabled} onChange={e=>setKind(e.target.value)}>
            {Object.entries(ARTIFACT_NAMES).map(([id,label])=><option key={id} value={id}>{label}</option>)}
          </select>}
        </div>}
        <textarea spellCheck={false} aria-label="Исходник артефакта" value={visibleText} readOnly={disabled}
          onChange={e=>setBody(e.target.value)} />
        <small>{visibleText.length.toLocaleString('ru')} / 100 000{!title.trim()?' · Введите название':''}</small>
      </div>:<div className="art-content" key={base.version+'-'+!!proposal}>
        <ArtifactViewer onDiagram={kind==='diagram'&&!disabled?setBody:undefined} kind={kind} content={visibleText} onShape={kind==='chart'&&!disabled?changeShape:undefined}/>
      </div>}
      {proposal?<footer className="art-proposal">
        <span>Предложение агента</span>
        <button type="button" onClick={()=>{setProposal(null);setAsk(true);}}>Отклонить</button>
        <button type="button" className="result-primary" onClick={()=>{setBody(proposal);setProposal(null);setTask('');}}>
          <Check size={15}/>Принять</button>
      </footer>:ask?<form className="art-ask" onSubmit={propose}>
        <input ref={prompt} aria-label="Что изменить в артефакте" placeholder="Что изменить?" maxLength={2000}
          value={task} onChange={e=>setTask(e.target.value)} disabled={disabled}/>
        {work==='ai'?<button type="button" onClick={onStop}><Square size={14}/>Стоп</button>:<>
          <IconButton label="Отменить запрос" onClick={()=>{setAsk(false);setTask('');}}><X size={16}/></IconButton>
          <button type="submit" className="result-primary" disabled={busy||disabled||!task.trim()}>Предложить</button>
        </>}
        <small>{work==='ai'?'Агент готовит предложение…':'Исходник и задание попадут в этот чат. Вы проверите результат перед заменой.'}</small>
      </form>:<footer>
        {base.id&&<IconButton label="Удалить артефакт" disabled={disabled} onClick={remove}><Trash2 size={15}/></IconButton>}
        {changed&&<IconButton label="Сбросить изменения" disabled={disabled} onClick={()=>{if(checkpoint())reset(base);}}><RotateCcw size={15}/></IconButton>}
        {onRewrite&&<button type="button" disabled={disabled||busy||!body.trim()} onClick={()=>setAsk(true)}>
          <Sparkles size={15}/>Изменить с ИИ</button>}
        <span>{changed?'Черновик':previous?'Ранняя версия':''}</span>
        <button type="button" className="result-primary" disabled={disabled||!valid||(!!base.id&&!previous&&!changed)} onClick={save}>
          {work==='save'?<Loader2 className="spin" size={15}/>:<Save size={15}/>}
          {!base.id?'Сохранить':previous&&!changed?'Восстановить':changed?'Сохранить версию':'Сохранено'}
        </button>
      </footer>}
    </>}
  </aside>;
}
