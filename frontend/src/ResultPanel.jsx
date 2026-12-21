import React, {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {ChevronLeft, ChevronRight, Download, FileDiff, FileText, History, Layers, MessageSquareQuote, X} from 'lucide-react';
import {artifactUrl} from './chat-artifacts';
import Markdown from './Markdown';
import {CompareFiles, VersionHistory} from './FileVersions';
import WordEditor from './WordEditor';
import PrivateAnswer from './PrivateAnswer';

const tabs=[['preview','Просмотр',FileText],['versions','Версии',History],['compare','Сравнить',FileDiff]];

export default function ResultPanel({result, api, onArtifact, onClose, onQuote, privateMode, busy, reportError, notify,
                                     onSaved, attachAction, readOnly=false, editorGuard, onRewrite}) {
  const {message,files,url}=result;
  const [file,setFile]=useState(result.file);
  const [view,setView]=useState('preview');
  const [pair,setPair]=useState(null);
  const [versions,setVersions]=useState(null);
  const [error,setError]=useState('');
  const [saved,setSaved]=useState(false);
  const [locked,setLocked]=useState(false);
  const editorRef=useRef(null);
  const mayClose=()=>editorRef.current?.canLeave()??true;
  useLayoutEffect(()=>{
    if(!editorGuard)return;
    editorGuard.current=mayClose;
    return ()=>{editorGuard.current=null;};
  },[editorGuard]);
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
    setLocked(false);
    if(justSaved)onSaved?.(next);
  }
  function changeView(next) {
    setView(next);setSaved(false);
    if(next==='compare'&&!pair)setPair([file,null]);
  }
  return <aside ref={panel} tabIndex={-1} aria-label="Просмотр результата" className="result-panel"
    onKeyDown={event=>{
      if(editorRef.current?.keyDown(event)){
        event.stopPropagation();event.preventDefault();return;
      }
      if(event.key!=='Escape')return;
      event.stopPropagation();event.preventDefault();
      if(active!=='preview')setView('preview');
      else if(mayClose())onClose();
    }}>
    <header>
      <FileText size={18}/><strong title={file?.name}>{file?.name || (message.private?'Приватный ответ':'Ответ')}</strong>
      {onArtifact&&<button type="button" className="art-convert" onClick={onArtifact} aria-label="Создать артефакт из ответа" title="Создать артефакт из ответа">
        <Layers size={15}/><span>Артефакт</span></button>}
      {file?active==='preview'&&!locked&&<a href={artifactUrl(file)} download={file.name} aria-label={'Скачать '+file.name}>
        <Download size={15}/>{file.extension.toUpperCase()}</a>:
        url&&<><a href={url+'/word'} download>Word</a><a href={url+'/pdf'} download>PDF</a></>}
      <button onClick={()=>{if(mayClose())onClose();}} aria-label="Закрыть просмотр" title="Закрыть просмотр"><X size={18}/></button>
    </header>
    {enabled&&<div className="version-tabs" role="group" aria-label="Работа с документом">
      {tabs.map(([id,text,Icon])=><button type="button" key={id} aria-pressed={active===id}
        disabled={locked} onClick={()=>changeView(id)}><Icon size={15}/>{text}</button>)}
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
        editorRef,onRewrite,readOnly}} onLock={setLocked} visible={active==='preview'} onSaved={next=>openFile(next,true)}/>
      {!locked&&file&&attachAction?.(file)}
    </div>
  </aside>;
}

function Preview({file,message,files,api,onQuote,privateMode,busy,reportError,notify,visible,readOnly,
                  editorRef,onRewrite,onLock,onSaved}) {
  const [page,setPage]=useState(1);
  const [data,setData]=useState(null);
  const [failure,setFailure]=useState('');
  const [mode,setMode]=useState(file?.extension==='pdf'?'page':'changes');
  const [selection,setSelection]=useState(null);
  const body=useRef(null);
  const pdf=file?.extension==='pdf';
  const word=file?.extension==='docx';
  const plain=file&&!word&&!pdf;
  useEffect(()=>{
    if(!file) return;
    const controller=new AbortController();
    api('/files/'+file.id+'/result?page='+page,{signal:controller.signal,cache:'no-store'})
      .then(value=>{if(!controller.signal.aborted)setData(value);})
      .catch(error=>{if(!controller.signal.aborted)setFailure(error.message);});
    return ()=>controller.abort();
  },[file,page,api]);
  useEffect(()=>{
    if(!visible||word){setSelection(null);return;}
    const capture=()=>{
      if(!body.current)return;
      const range=window.getSelection();
      if(!range?.rangeCount||!body.current.contains(range.getRangeAt(0).commonAncestorContainer))return;
      const text=range.toString();
      setSelection(text.trim()?{text}:null);
    };
    document.addEventListener('selectionchange',capture);
    return ()=>document.removeEventListener('selectionchange',capture);
  },[visible,word]);
  function changePage(next) {
    setPage(next);setData(null);setFailure('');setSelection(null);
    body.current.scrollTop=0;
  }
  if(word&&data)return <WordEditor rows={data.rows} {...{file,api,onSaved,visible,busy,editorRef,onLock}}
    readOnly={readOnly||privateMode} onQuote={privateMode?null:onQuote} onRewrite={privateMode?null:onRewrite}/>;
  const tooLong=selection?.text?.length>5000;
  const allowQuote=!busy&&!(file&&privateMode);
  const modes=[['page','Страница'],['text','Текст']];
  return <>
    {(pdf||(plain&&data?.pages>1))&&<div className="result-options">
      {!plain&&<div role="group" aria-label="Вид документа">
        {modes.map(([key,title])=><button key={key} aria-pressed={mode===key}
          onClick={()=>{setSelection(null);setMode(key);}}>{title}</button>)}
      </div>}
      {(plain||pdf)&&<div>
        <button aria-label="Предыдущая страница" disabled={page<=1} onClick={()=>changePage(page-1)}><ChevronLeft size={16}/></button>
        <span>{page} / {data?.pages||'…'}</span>
        <button aria-label="Следующая страница" disabled={!data||page>=data.pages} onClick={()=>changePage(page+1)}><ChevronRight size={16}/></button>
      </div>}
    </div>}
    <div className="result-body" ref={body}>
      {message?<Markdown text={message.text} sourceUrls={message.private?new Set():undefined} files={files}/>:
        failure?<p role="alert">{failure}</p>:!data?<p role="status">Открываю документ…</p>:
        pdf?mode==='page'?<img src={'data:image/jpeg;base64,'+data.jpeg} alt={'Страница '+page}/>:
          data.text?<pre>{data.text}</pre>:<p className="muted">У страницы нет текстового слоя.</p>:
          <pre>{data.text||'В документе нет текста.'}</pre>}
    </div>
    {message?.private&&<PrivateAnswer api={api} review={message.review} deck={message.deck} result={message.text} restoration={message.restoration} unusedValues={message.unusedValues} notify={notify} reportError={reportError}/>}
    {onQuote&&<footer>
      {tooLong?'Выделите до 5 000 символов.':message?.private&&!privateMode?'Для цитирования включите приватный режим.':
        file&&privateMode?'В приватном режиме прикрепите локальную копию файла.':
        pdf&&mode==='page'?'Для выделения фрагмента откройте «Текст».':
        selection?<><span title={selection.text}>«{selection.text}»</span>
          <button className="result-primary" disabled={!allowQuote} onClick={()=>{
            if(onQuote(selection.text,file,page))setSelection(null);
          }}><MessageSquareQuote size={15}/>В запрос</button></>:
        'Выделите фрагмент, чтобы добавить его в запрос.'}
    </footer>}
  </>;
}
