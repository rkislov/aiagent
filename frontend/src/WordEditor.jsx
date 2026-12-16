import React, {memo, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useReducer, useRef, useState} from 'react';
import {ArrowUp, Check, ChevronDown, Download, LoaderCircle, MessageSquareQuote, Pencil, Redo2, Save, Sparkles, Undo2, X} from 'lucide-react';
import {downloadWord} from './file-versions';
import {draftReducer, editLimit, initialDraft, paragraphLimit, previewText, replacement, rewritePrompt, insertSuggestion, selectionAt, size} from './word-editor';

function pickText(container) {
  const selection=window.getSelection();
  if(!selection?.rangeCount||selection.isCollapsed)return null;
  const range=selection.getRangeAt(0);
  if(!container.contains(range.commonAncestorContainer))return null;
  const node=range.commonAncestorContainer;
  const element=node.nodeType===1?node:node.parentElement;
  const paragraph=element.closest('[data-path]');
  const text=selection.toString();
  if(!text.trim())return null;
  if(text.length>5000)return {long:true};
  if(element.closest('del')||range.cloneContents().querySelector('del'))return {mixed:true};
  const path=paragraph?.dataset.path;
  return path?{path,text,start:selectionAt(paragraph,range)}:{text};
}

function scrollTo(element,block='nearest') {
  if(!element)return;
  element.focus({preventScroll:true});
  element.scrollIntoView({block});
}

function EditBox({target, saving, busy, onRewrite, onApply, onCancel, guard}) {
  const [value,setValue]=useState(target.text);
  const [ask,setAsk]=useState(!!target.ask);
  const [instruction,setInstruction]=useState('');
  const [waiting,setWaiting]=useState(false);
  const [suggested,setSuggested]=useState(false);
  const [error,setError]=useState('');
  const input=useRef(null);
  const changed=value!==target.text;
  const disabled=waiting||saving;
  const locked=useRef(false);
  useImperativeHandle(guard,()=>({dirty:changed||!!instruction.trim()||waiting}),[changed,instruction,waiting]);
  useLayoutEffect(()=>{
    const el=input.current;
    el.style.height='auto';
    el.style.height=el.scrollHeight+3+'px';
  },[ask,value,instruction]);
  useLayoutEffect(()=>{
    if(!waiting)scrollTo(input.current,'center');
  },[ask,waiting]);
  async function submit(event) {
    event.preventDefault();
    if(disabled||locked.current)return;
    setError('');
    if(!ask) {
      if(!changed)return;
      try{onApply(value);}catch(e){setError(e.message);}
      return;
    }
    if(!instruction.trim()||!onRewrite||busy)return;
    setWaiting(true);locked.current=true;
    try{
      const answer=await onRewrite(rewritePrompt(value,instruction));
      if(typeof answer!=='string'||!answer.trim())throw Error('Нет готового текста для замены. Проверьте ответ в чате.');
      setValue(insertSuggestion(value,answer));
      setSuggested(true);setAsk(false);setInstruction('');
    }catch(e){setError(e.message);}
    finally{setWaiting(false);locked.current=false;}
  }
  return <form className="word-box" onSubmit={submit}
    onKeyDown={event=>{
      if(!event.nativeEvent.isComposing&&(event.ctrlKey||event.metaKey)&&event.key==='Enter')submit(event);
    }}>
    <div className="word-box-label">{ask?<><Sparkles size={14}/>Изменить с ИИ</>:
      suggested?<><Sparkles size={14}/>Предложение агента · проверьте текст</>:
      <><Pencil size={14}/>{target.all?'Изменить абзац':'Заменить фрагмент'}</>}</div>
    {(ask||suggested||!target.all)&&<blockquote>{target.before}<mark>{ask?value:target.text}</mark>{target.after}</blockquote>}
    <textarea key={ask?'ask':'edit'} ref={input} rows={1}
      value={ask?instruction:value} disabled={disabled}
      aria-label={ask?'Задание агенту':'Новый текст'} maxLength={ask?2000:paragraphLimit*2}
      placeholder={ask?'Например, уточни срок оплаты':'Пустое поле удалит текст'}
      onChange={event=>{setError('');(ask?setInstruction:setValue)(event.target.value);}}/>
    {error&&<p role="alert">{error}</p>}
    {ask?<small role="status">{waiting?'Агент готовит вариант в чате…':'В текущий чат отправятся выделенный текст и задание.'}</small>:
      value===''?<small>Текст будет отмечен как удалённый.</small>:suggested&&!changed?<small>Агент вернул исходный текст.</small>:null}
    <div className="word-tools">
      {!ask&&onRewrite&&<button type="button" className="word-ai" disabled={disabled||busy||!value.trim()||value.length>5000}
        onClick={()=>{setAsk(true);setError('');}}><Sparkles size={14}/>Изменить с ИИ</button>}
      <button type="button" disabled={disabled} onClick={()=>{
        if(ask&&!target.ask){setAsk(false);setInstruction('');setError('');}
        else onCancel();
      }}>{ask&&!target.ask?'Назад':'Отмена'}</button>
      <button type="submit" className="result-primary" disabled={disabled||(ask?(busy||!onRewrite||!instruction.trim()):!changed)}
        title="⌘ / Ctrl + Enter">{ask?(waiting?<><LoaderCircle size={15}/>Жду ответ</>:<><ArrowUp size={15}/>Отправить в чат</>):
          <><Check size={15}/>Применить</>}</button>
    </div>
  </form>;
}

const modes=[['before','Было'],['changes','Правки'],['after','Стало']];
// A selectionchange can fire on each character. Reuse the full document tree
// until a paragraph, the selected revision mode or the editing form changes.
const WordBody=memo(function WordBody({body,rows,mode,edits,canEdit,target,editRow,children}) {
  return <div ref={body} className="result-body word-body">
    {rows.map(({runs,editorPath,heading},i)=>{
      const changed=runs.some(([kind])=>kind!=='text');
      const path=canEdit&&!changed?editorPath:'';
      const edit=edits.get(path);
      const active=path&&target?.path===path;
      const fullText=edit&&previewText(runs[0][1],edit);
      return <div key={i} className={'word-row'+(path?' can-edit':'')+(active?' editing':'')}
        data-change={changed||undefined} data-draft={edit?'true':undefined}>
        {!active&&<p className={heading?'result-heading':undefined} tabIndex={-1} data-path={path||''}>
          {edit?fullText||<del>{edit.old}</del>:runs.map(([kind,value],j)=>{
            if(kind==='text')return value;
            if(mode==='changes')return kind==='ins'?<ins key={j}>{value}</ins>:<del key={j}>{value}</del>;
            return (kind==='ins')===(mode==='after')?value:null;
          })}
        </p>}
        {path&&!target&&<button className="word-pen" type="button" aria-label={'Изменить абзац '+(i+1)}
          title="Изменить абзац" onClick={()=>editRow({path,text:edit?fullText:runs[0][1],start:0,all:true})}><Pencil size={14}/></button>}
        {active&&children}
      </div>;
    })}
  </div>;
});

export default function WordEditor({rows,file,api,onQuote,onRewrite,onSaved,visible,readOnly,busy,editorRef,onLock}) {
  const [draft,dispatch]=useReducer(draftReducer,initialDraft);
  const [target,setTarget]=useState(null);
  const [selection,setSelection]=useState(null);
  const [mode,setMode]=useState('changes');
  const [problem,setProblem]=useState('');
  const [saving,setSaving]=useState('');
  const body=useRef(null),change=useRef(-1),request=useRef(null),guard=useRef(null);
  const {edits,undo,redo}=draft;
  const dirty=edits.size>0;
  const sources=useMemo(()=>new Map(rows.filter(r=>r.editorPath).map(r=>[r.editorPath,r.runs[0][1]])),[rows]);
  const changed=useMemo(()=>rows.some(r=>r.runs.some(([kind])=>kind!=='text')),[rows]);
  const canEdit=!readOnly&&sources.size>0;
  const editable=canEdit&&!!selection?.path;
  const locked=!!target||dirty||!!saving;
  useLayoutEffect(()=>{onLock(locked);},[locked,onLock]);
  useEffect(()=>{
    if(!locked)return;
    const beforeUnload=event=>{if(dirty||saving||guard.current?.dirty){event.preventDefault();event.returnValue=true;}};
    window.addEventListener('beforeunload',beforeUnload);
    return ()=>window.removeEventListener('beforeunload',beforeUnload);
  },[locked,dirty,saving]);
  useEffect(()=>()=>request.current?.abort(),[]);
  useEffect(()=>{
    if(!visible||target||saving){setSelection(null);return;}
    const capture=()=>{
      if(!body.current)return;
      const part=pickText(body.current);
      if(part||body.current.contains(window.getSelection()?.anchorNode))setSelection(part);
    };
    document.addEventListener('selectionchange',capture);
    return ()=>document.removeEventListener('selectionchange',capture);
  },[visible,target,saving]);
  function focusRow(path){
    requestAnimationFrame(()=>scrollTo(body.current?.querySelector('[data-path="'+CSS.escape(path)+'"]')));
  }
  function finish() {
    setTarget(null);setSelection(null);setProblem('');focusRow(target.path);
  }
  function apply(value) {
    const edit=replacement(edits.get(target.path),target,value);
    dispatch({type:'edit',edit});finish();
  }
  const begin=useCallback((part,ask=false)=>{
    if(!canEdit||target||saving||!sources.has(part.path))return;
    const source=sources.get(part.path);
    const chars=Array.from(previewText(source,edits.get(part.path)));
    const end=part.start+size(part.text);
    const before=(part.start>45?'…':'')+chars.slice(Math.max(0,part.start-45),part.start).join('');
    const after=chars.slice(end,end+45).join('')+(chars.length>end+45?'…':'');
    setProblem('');setSelection(null);
    setTarget({...part,source,ask,before,after});
  },[canEdit,target,saving,sources,edits]);
  function step(type) {
    const item=(type==='undo'?undo:redo).at(-1);
    if(!item||saving||target)return;
    dispatch({type});setSelection(null);setProblem('');focusRow(item.path);
  }
  function discard() {
    if(!window.confirm('Сбросить все несохранённые изменения?'))return;
    dispatch({type:'reset'});setSelection(null);setProblem('');
  }
  async function save(kind) {
    if(!dirty||readOnly||target||request.current)return;
    const batch=Array.from(edits.values());
    if(batch.reduce((n,edit)=>n+size(edit.old)+size(edit.new),0)>editLimit) {
      setProblem('Слишком много текста. Сохраните изменения отдельными версиями.');return;
    }
    const controller=new AbortController();
    request.current=controller;setSaving(kind);setProblem('');
    const path='/files/'+file.id+'/editor/';
    const payload={edits:batch};
    try {
      if(kind==='save') {
        const response=await api(path+'versions',{method:'POST',signal:controller.signal,body:JSON.stringify(payload)});
        if(!controller.signal.aborted)onSaved(response.file);
      }else{
        await downloadWord(path+'download',payload,file.name.replace(/\.docx$/i,'')+' — правки.docx',controller.signal);
      }
    } catch(e) {
      if(!controller.signal.aborted)setProblem(e.message);
    } finally {request.current=null;setSaving('');}
  }
  useImperativeHandle(editorRef,()=>({
    canLeave:()=>!saving&&(!dirty&&!guard.current?.dirty||window.confirm('Закрыть документ без сохранения изменений?')),
    keyDown(event){
      if(event.key==='Escape'&&target) {
        if(!saving&&(!guard.current?.dirty||window.confirm('Отменить правку этого фрагмента?')))finish();
        return true;
      }
      if(!visible||target||readOnly||!(event.ctrlKey||event.metaKey)||event.altKey)return false;
      if(event.code==='KeyZ'){step(event.shiftKey?'redo':'undo');return true;}
      if(event.code==='KeyY'){step('redo');return true;}
      if(event.code==='KeyS'&&dirty){save('save');return true;}
      return false;
    },
  }));
  function jump(key) {
    const changes=body.current.querySelectorAll(key);
    if(!changes.length)return;
    change.current=(change.current+1)%changes.length;
    const element=changes[change.current];
    element.scrollIntoView({block:'center'});
    if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches)
      element.animate([{background:'var(--surface-raised)'},{background:'transparent'}],1200);
  }
  return <>
    {changed&&<div className="result-options">
      <div role="group" aria-label="Вид документа">
        {modes.map(([key,title])=><button key={key} aria-pressed={mode===key} disabled={locked}
          onClick={()=>{setSelection(null);setMode(key);}}>{title}</button>)}
      </div>
      {mode==='changes'&&!locked&&<button onClick={()=>jump('[data-change]')}>К правке ↓</button>}
    </div>}
    <WordBody {...{body,rows,mode,edits,target}} canEdit={canEdit&&!saving} editRow={begin}>
      {target&&<EditBox {...{target,guard,saving,busy,onRewrite}} onApply={apply} onCancel={finish}/>}
    </WordBody>
    {problem&&<div role="alert" className="word-error">{problem}</div>}
    {!target&&selection&&(onQuote||canEdit)&&<footer className="word-selection">
      {selection.mixed?'Откройте «Было» или «Стало», чтобы процитировать одну редакцию.':
        selection.long?'Выделите до 5 000 символов.':
        !editable&&(!onQuote||dirty)?'Выберите фрагмент одного абзаца без исправлений.':
        <><span title={selection.text}>«{selection.text}»</span>
          {editable&&<button onClick={()=>begin(selection)}><Pencil size={14}/>Заменить</button>}
          {editable&&onRewrite&&<button disabled={busy} className="word-ai" onClick={()=>begin(selection,true)}>
            <Sparkles size={15}/>Изменить с ИИ</button>}
          {onQuote&&!dirty&&<button className={editable?'':'result-primary'} disabled={busy} onClick={()=>{
            if(onQuote(selection.text,file,1))setSelection(null);
          }}><MessageSquareQuote size={15}/>В запрос</button>}</>}
    </footer>}
    {!target&&canEdit&&(dirty||redo.length>0)?<footer className="word-actions">
      <button type="button" title="Отменить" aria-label="Отменить" disabled={!!saving||!undo.length} onClick={()=>step('undo')}><Undo2 size={16}/></button>
      <button type="button" title="Повторить" aria-label="Повторить" disabled={!!saving||!redo.length} onClick={()=>step('redo')}><Redo2 size={16}/></button>
      <button className="word-count" title="Показать следующее изменение" disabled={!dirty} onClick={()=>jump('[data-draft]')}>
        <span aria-live="polite">Правки · {edits.size}</span><ChevronDown size={14}/></button>
      {dirty&&<button title="Сбросить все правки" aria-label="Сбросить все правки" disabled={!!saving} onClick={discard}><X size={15}/></button>}
      <button title="Скачать копию с правками без сохранения в библиотеку" aria-label="Скачать копию" disabled={!!saving||!dirty}
        onClick={()=>save('download')}>{saving==='download'?<LoaderCircle size={16}/>:<Download size={16}/>}</button>
      <button className="result-primary" disabled={!!saving||!dirty} onClick={()=>save('save')} title="Сохранить копию с исправлениями Word">
        <Save size={15}/>{saving==='save'?'Сохраняю…':'Сохранить версию'}</button>
    </footer>:!target&&!selection&&!readOnly&&<footer>
      {canEdit?onRewrite?'Выделите текст для ИИ или измените абзац карандашом.':'Выделите текст или нажмите на карандаш у абзаца.':
        'Нет доступных для правки абзацев. Откройте исходную версию без исправлений.'}
    </footer>}
  </>;
}
