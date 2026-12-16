import React, {useEffect, useRef, useState} from 'react';
import {ChevronLeft, ChevronRight, Download, FileDiff, FileText, History, MessageSquareQuote, Pencil, Save, X} from 'lucide-react';
import {artifactUrl} from './chat-artifacts';
import Markdown from './Markdown';
import {CompareFiles, VersionHistory} from './FileVersions';
import {downloadWord} from './file-versions';
import PrivateAnswer from './PrivateAnswer';

function WordText({rows, mode}) {
  return rows.map(({runs,path,heading}, i) => {
    const changed = runs.some(([kind])=>kind!=='text');
    return <p key={i} className={heading?'result-heading':undefined} data-path={changed?'':path} data-change={changed || undefined}>
      {runs.map(([kind,value], j) => {
        if(kind==='text') return value;
        if(mode==='changes') return kind==='ins'?<ins key={j}>{value}</ins>:<del key={j}>{value}</del>;
        return (kind==='ins')===(mode==='after') ? value : null;
      })}
    </p>;
  });
}

function selectedPart(container) {
  const selection=window.getSelection();
  if(!selection?.rangeCount || selection.isCollapsed) return null;
  const range=selection.getRangeAt(0);
  if(!container.contains(range.commonAncestorContainer)) return null;
  const node=range.commonAncestorContainer;
  const element=node.nodeType===1?node:node.parentElement;
  const paragraph=element.closest('[data-path]');
  const text=selection.toString();
  if(container.querySelector('del') && text.length<=5000){
    const parts=range.cloneContents();
    if(parts.querySelector('del') || element.closest('del'))return {mixed:true};
  }
  return text.trim()?{text,path:paragraph?.dataset.path}:null;
}

const tabs=[['preview','Просмотр',FileText],['versions','Версии',History],['compare','Сравнить',FileDiff]];

export default function ResultPanel({result, api, onClose, onQuote, privateMode, busy, reportError, notify,
                                     onSaved, attachAction, readOnly=false}) {
  const {message,files,url}=result;
  const [file,setFile]=useState(result.file);
  const [view,setView]=useState('preview');
  const [pair,setPair]=useState(null);
  const [versions,setVersions]=useState(null);
  const [error,setError]=useState('');
  const [saved,setSaved]=useState(false);
  const [edit,setEdit]=useState(null);
  const [saving,setSaving]=useState(false);
  const panel=useRef(null);
  const enabled=!!file && !privateMode;
  const active=enabled?view:'preview';
  const needsHistory=active!=='preview';
  useEffect(()=>{
    panel.current.focus({preventScroll:true});
  },[file?.id]);
  useEffect(()=>{
    if(!needsHistory)return;
    const controller=new AbortController();
    setError('');setVersions(null);
    api('/files/'+file.id+'/versions',{signal:controller.signal,cache:'no-store'})
      .then(data=>{if(!controller.signal.aborted)setVersions(data.versions);})
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[needsHistory,file?.id,api]);
  function openFile(next,justSaved=false) {
    if(file?.id!==next.id)setFile(next);
    setSaved(justSaved);setPair(null);setView('preview');
    panel.current.focus({preventScroll:true});
    setEdit(null);
    if(justSaved)onSaved?.(next);
  }
  function changeView(next) {
    setView(next);setSaved(false);
    if(next==='compare'&&!pair)setPair([file,null]);
  }
  return <aside ref={panel} tabIndex={-1} aria-label="Просмотр результата" className="result-panel"
    onKeyDown={event=>{
      if(event.key!=='Escape')return;
      event.stopPropagation();event.preventDefault();
      if(saving)return;
      if(edit)setEdit(null);
      else if(active!=='preview')setView('preview');
      else onClose();
    }}>
    <header>
      <FileText size={18}/><strong title={file?.name}>{file?.name || (message.private?'Приватный ответ':'Ответ')}</strong>
      {file?active==='preview'&&<a href={artifactUrl(file)} download={file.name} aria-label={'Скачать '+file.name}>
        <Download size={15}/>{file.extension.toUpperCase()}</a>:
        url&&<><a href={url+'/word'} download>Word</a><a href={url+'/pdf'} download>PDF</a></>}
      <button disabled={!!saving} onClick={onClose} aria-label="Закрыть просмотр" title="Закрыть просмотр"><X size={18}/></button>
    </header>
    {enabled&&<div className="version-tabs" role="group" aria-label="Работа с документом">
      {tabs.map(([id,text,Icon])=><button type="button" key={id} aria-pressed={active===id}
        disabled={!!edit} onClick={()=>changeView(id)}><Icon size={15}/>{text}</button>)}
    </div>}
    {saved&&<div className="version-saved" role="status">Новая версия в «Моих файлах»
      <button type="button" onClick={()=>setSaved(false)} aria-label="Скрыть уведомление"><X size={14}/></button></div>}
    {active==='versions'&&<VersionHistory current={file} versions={versions} error={error} onOpen={openFile}
      onCompare={next=>{
        panel.current.focus({preventScroll:true});setPair(next);setView('compare');
      }}/>}
    {active==='compare'&&pair&&<CompareFiles api={api} pair={pair} onChange={setPair} versions={versions}/>}
    <div className="version-preview" hidden={active!=='preview'}>
      <Preview key={file?.id} {...{file,message,files,api,onQuote,privateMode,busy,reportError,notify,
        edit,setEdit,saving,setSaving,readOnly}} visible={active==='preview'} onSaved={next=>openFile(next,true)}/>
      {!edit&&file&&attachAction?.(file)}
    </div>
  </aside>;
}

function Preview({file,message,files,api,onQuote,privateMode,busy,reportError,notify,visible,readOnly,
                  edit,setEdit,saving,setSaving,onSaved}) {
  const [page,setPage]=useState(1);
  const [data,setData]=useState(null);
  const [failure,setFailure]=useState('');
  const [mode,setMode]=useState(file?.extension==='pdf'?'page':'changes');
  const [selection,setSelection]=useState(null);
  const [problem,setProblem]=useState('');
  const body=useRef(null), request=useRef(null);
  const changeIndex=useRef(-1);
  const pdf=file?.extension==='pdf';
  const word=file?.extension==='docx';
  const plain=file&&!word&&!pdf;
  const changed=data?.rows?.some(row=>row.runs.some(([kind])=>kind!=='text'));
  useEffect(()=>{
    return ()=>request.current?.abort();
  },[]);
  useEffect(()=>{
    if(!file) return;
    const controller=new AbortController();
    api('/files/'+file.id+'/result?page='+page,{signal:controller.signal,cache:'no-store'})
      .then(value=>{if(!controller.signal.aborted)setData(value);})
      .catch(error=>{if(!controller.signal.aborted)setFailure(error.message);});
    return ()=>controller.abort();
  },[file,page,api]);
  useEffect(()=>{
    if(!visible){setSelection(null);return;}
    const capture=()=>{
      if(!body.current)return;
      const part=selectedPart(body.current);
      if(part || body.current.contains(window.getSelection()?.anchorNode))setSelection(part);
    };
    document.addEventListener('selectionchange',capture);
    return ()=>document.removeEventListener('selectionchange',capture);
  },[visible]);
  function changePage(next) {
    setPage(next);setData(null);setFailure('');setSelection(null);
    body.current.scrollTop=0;
  }
  async function saveRevision(kind) {
    const controller=new AbortController();
    request.current=controller;
    setSaving(kind);setProblem('');
    try {
      const prefix='/files/'+file.id;
      if(kind==='save') {
        const data=await api(prefix+'/versions',{method:'POST',signal:controller.signal,body:JSON.stringify(edit)});
        if(!controller.signal.aborted)onSaved(data.file);
      } else {
        await downloadWord(prefix+'/revision',edit,file.name.replace(/\.docx$/i,'')+' — правка.docx',controller.signal);
        setEdit(null);setSelection(null);
      }
    } catch(error) {
      if(!controller.signal.aborted)setProblem(error.message);
    } finally {setSaving(false);}
  }
  const tooLong=selection?.text?.length>5000;
  const allowQuote=!busy&&!(file&&privateMode);
  const modes=pdf?[['page','Страница'],['text','Текст']]:[['before','Было'],['changes','Правки'],['after','Стало']];
  return <>
    {(changed||pdf||(plain&&data?.pages>1))&&<div className="result-options">
      {!plain&&<div role="group" aria-label="Вид документа">
        {modes.map(([key,title])=><button key={key} aria-pressed={mode===key} disabled={!!edit}
          onClick={()=>{setSelection(null);setMode(key);}}>{title}</button>)}
      </div>}
      {(plain||pdf)&&<div>
        <button aria-label="Предыдущая страница" disabled={page<=1} onClick={()=>changePage(page-1)}><ChevronLeft size={16}/></button>
        <span>{page} / {data?.pages||'…'}</span>
        <button aria-label="Следующая страница" disabled={!data||page>=data.pages} onClick={()=>changePage(page+1)}><ChevronRight size={16}/></button>
      </div>}
      {changed&&mode==='changes'&&<button onClick={()=>{
        const area=body.current;
        const changes=[...area.querySelectorAll('p[data-change]')];
        changeIndex.current=(changeIndex.current+1)%changes.length;
        const target=changes[changeIndex.current];
        target.scrollIntoView({block:'center'});
        target.animate([{background:'var(--surface-raised)'},{background:'transparent'}],1200);
      }}>К правке ↓</button>}
    </div>}
    <div className="result-body" ref={body}>
      {message?<Markdown text={message.text} files={files}/>:
        failure?<p role="alert">{failure}</p>:!data?<p role="status">Открываю документ…</p>:
        pdf?mode==='page'?<img src={'data:image/jpeg;base64,'+data.jpeg} alt={'Страница '+page}/>:
          data.text?<pre>{data.text}</pre>:<p className="muted">У страницы нет текстового слоя.</p>:
          plain?<pre>{data.text||'В документе нет текста.'}</pre>:<WordText rows={data.rows} mode={mode}/>}
    </div>
    {message?.private&&<PrivateAnswer result={message.text} unusedValues={message.unusedValues} notify={notify} reportError={reportError}/>}
    {edit?<div className="result-editor">
      <small>Замена в копии Word · оставьте поле пустым для удаления</small><del>{edit.old}</del>
      <textarea aria-label="Новый текст" value={edit.new} autoFocus disabled={!!saving} maxLength={5000} onChange={e=>setEdit({...edit,new:e.target.value})}/>
      {problem&&<p role="alert">{problem}</p>}
      <div><button disabled={!!saving} onClick={()=>setEdit(null)}>Отмена</button>
        <button disabled={!!saving||edit.old===edit.new} onClick={()=>saveRevision('download')} title="Скачать без сохранения в библиотеку">
          <Download size={15}/>{saving==='download'?'Готовлю…':'Скачать копию'}
        </button>
        <button className="result-primary" disabled={!!saving||edit.old===edit.new} onClick={()=>saveRevision('save')}>
          <Save size={15}/>{saving==='save'?'Сохраняю…':'Сохранить версию'}
        </button></div>
    </div>:(onQuote||(word&&!readOnly&&!privateMode))&&<footer>
      {selection?.mixed?'Откройте «Было» или «Стало», чтобы процитировать одну редакцию.':
        tooLong?'Выделите до 5 000 символов.':message?.private&&!privateMode?'Для цитирования включите приватный режим.':
        file&&privateMode?'В приватном режиме прикрепите локальную копию файла.':
        pdf&&mode==='page'?'Для выделения фрагмента откройте «Текст».':
        word&&selection&&!selection.path&&!onQuote?'Для замены выделите фрагмент одного абзаца без исправлений.':
        selection?<><span title={selection.text}>«{selection.text}»</span>
          {word&&!readOnly&&selection.path&&<button onClick={()=>{setProblem('');setEdit({path:selection.path,old:selection.text,new:selection.text});}}>
            <Pencil size={14}/>Заменить</button>}
          {onQuote&&<button className="result-primary" disabled={!allowQuote} onClick={()=>{
            if(onQuote(selection.text,file,page))setSelection(null);
          }}><MessageSquareQuote size={15}/>В запрос</button>}</>:
        word?'Для замены выделите текст в абзаце без исправлений.':'Выделите фрагмент, чтобы добавить его в запрос.'}
    </footer>}
  </>;
}
