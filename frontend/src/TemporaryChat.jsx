import React, {useEffect, useRef, useState} from 'react';
import {ArrowUp, Clock3, LockKeyhole, Paperclip, Square, X} from 'lucide-react';
import {documentText, privateChat, validatePrivateFiles} from './private-chat';
import PresentationProfile from './PresentationProfile';
import ReasoningMenu from './ReasoningMenu';
import {reasoningMenu} from './reasoning';
import {isPresentationTask, presentationTask} from './presentation-profiles';
import {PrivateDeck,PrivateReview} from './PrivateAnswer';
import {turnValues} from './private-chunks';
import {fileDigest, fileFormat, PRIVATE_FILE_ACCEPT, PRIVATE_FILE_LIMIT_MIB} from './officeUpload';
import {FailoverOption, priorities, RouteReceipt} from './AutoRouting';
import Markdown from './Markdown';
import TokenBudget, {useTokenBudget} from './TokenBudget';
import {contextTokens, estimateTokens} from './token-budget';

const lifetime=60*60*1000;

export default function TemporaryChat({api,workspace,candidates,models,initialModel,initialPrivate,initialRouting,projectId,localOnly,requiredPrivacy,onClose}){
  const dialog=useRef(null), list=useRef(null), picker=useRef(null), active=useRef(null);
  const [expires]=useState(()=>Date.now()+lifetime);
  const [remaining,setRemaining]=useState(60);
  const [text,setText]=useState(''), [files,setFiles]=useState([]), [history,setHistory]=useState([]);
  const [stage,setStage]=useState(''), [error,setError]=useState('');
  const [selection,setSelection]=useState(initialRouting?'auto/'+initialRouting.priority:initialModel);
  const [inheritedTrust]=useState(!!initialRouting?.trusted_only);
  const [failover,setFailover]=useState(initialRouting?.failover!==false);
  const [privacy,setPrivacy]=useState(initialPrivate);
  const [profile,setProfile]=useState('auto');
  const offerProfile=privacy && (files.length>0 || isPresentationTask(text));
  const task=offerProfile && profile!=='auto' ? presentationTask(text.trim(),profile) : text;
  useEffect(()=>{if(!offerProfile)setProfile('auto');},[offerProfile]);
  const routing=selection?.startsWith('auto/')?{
    priority:selection.slice(5),trusted_only:privacy||inheritedTrust,failover
  }:null;
  const model=routing?initialModel:selection;
  const [thinking,setThinking]=useState(null);
  const effort=workspace.reasoning_options && reasoningMenu({workspace,model,routing,candidates,selection:thinking,
    models,changeModel:history.length?null:setSelection});
  const [connection,setConnection]=useState(null);
  const busy=!!stage;
  const budget=useTokenBudget(api,null,busy);
  const context=React.useMemo(()=>contextTokens(history.slice(-20).flatMap(turn=>[
    {role:'user',text:typeof turn.prompt==='string'?turn.prompt:turn.text},{role:'assistant',text:turn.answer}
  ])),[history]);
  const serverMask=privacy&&!localOnly&&!!connection?.connection;
  const withoutFiles=privacy && (!!files.length || history.slice(-20).some(turn=>turn.documents.length));
  const estimate=busy?0:estimateTokens({draft:task,context,files,serverMask,withoutFiles});
  const target=localOnly ? (models.length?'Локально':null) : connection?.localModel || connection?.model;
  const close=useRef(onClose);
  close.current=onClose;
  function end(){
    active.current?.controller.abort();
    active.current=null;
    close.current();
  }
  useEffect(()=>{
    dialog.current.showModal();
    const tick=()=>{
      const left=expires-Date.now();
      if(left<=0)end();
      else setRemaining(Math.ceil(left/60000));
    };
    const timer=setInterval(tick,1000);
    document.addEventListener('visibilitychange',tick);
    window.addEventListener('pagehide',end);
    return ()=>{
      clearInterval(timer);
      document.removeEventListener('visibilitychange',tick);
      window.removeEventListener('pagehide',end);
      active.current?.controller.abort();
    };
  },[]);
  useEffect(()=>{
    if(!privacy||localOnly)return;
    const controller=new AbortController();
    api('/privacy/model'+(projectId?'?project_id='+projectId:''),{cache:'no-store',signal:controller.signal}).then(setConnection)
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[privacy,localOnly,projectId]);
  useEffect(()=>{
    const el=list.current;
    if(el)el.scrollTop=el.scrollHeight;
  },[history]);
  async function add(incoming){
    if(active.current||!incoming.length)return;
    const run={controller:new AbortController()};
    active.current=run;
    setStage('Проверяю файлы…');
    try{
      const additions=Array.from(incoming);
      validatePrivateFiles(additions);
      const next=[...files], keys=new Set(files.map(item=>item.key));
      for(const file of additions){
        const key=fileFormat(file)+':'+await fileDigest(file,run.controller.signal);
        if(!keys.has(key)){
          next.push({key,local:file,name:file.name});
          keys.add(key);
        }
      }
      setFiles(next);setError('');
    }catch(e){if(!run.controller.signal.aborted)setError(e.message);}
    finally{if(active.current===run){active.current=null;setStage('');}}
  }
  async function send(e){
    e.preventDefault();
    if(active.current||disabled)return;
    if(Date.now()>=expires)return end();
    const run={controller:new AbortController()};
    active.current=run;
    const {signal}=run.controller;
    let receipt;
    const ask=async messages=>{
      signal.throwIfAborted();
      if(Date.now()>=expires){end();return;}
      if(messages.join('').length>200000)throw Error('Слишком много текста. Откройте новый временный чат.');
      const body=JSON.stringify({model,messages,project_id:projectId,masked:privacy,local_only:!!localOnly,
        ...(routing?{routing}:{}),...(effort?.request==null?{}:{reasoning:effort.request})});
      const result=await api('/temporary-chat',{method:'POST',cache:'no-store',signal,body});
      receipt=result.routing;
      return result.text;
    };
    setError('');setStage('Читаю запрос…');
    try{
      const prior=history.slice(-20).flatMap(turn=>[turn.prompt,turn.answer]);
      const docs=[],parts=[];
      let total=0;
      for(const {local} of files){
        const part=await documentText(local,{signal,stage:setStage,segmented:privacy});
        parts.push(part);
        const content=part.blocks || [part.text];
        signal.throwIfAborted();
        if(!content.some(s=>s.trim()))throw Error('В одном из файлов нет текста.');
        docs.push('\n\nПриложенный документ\n',...content);
        total+=part.size??part.text.length;
        if(!privacy&&total>100000)throw Error('Для документов больше 100 000 знаков откройте временный чат с обезличиванием.');
      }
      const prompt=privacy?[task,...docs]:text+docs.join('');
      let answer, restoration, protectedValues, deck, review;
      if(privacy){
        const result=await privateChat({usePublishedNer:true,api,run,task,files:files.map(item=>item.local),parts,model,routing,localOnly,projectId,connection,onConnectionChange:setConnection,
          previousDeck:files.length ? undefined : history.at(-1)?.deck,
          protectedValues:[...new Set(history.slice(-20).flatMap(turn=>turn.protectedValues))],
          onProtectedValues:values=>{protectedValues=values;},
          context:prior.flatMap((v,i)=>[i%2?'\n\nОтвет\n':'\n\nВопрос\n',...[v].flat()]),
          stage:setStage,analyze:message=>ask([message])});
        answer=result.text;
        deck=result.deck;
        review=result.review;
        restoration=result.restoration;
        protectedValues=turnValues(protectedValues,[...prompt,'\n',answer]);
      }else{
        setStage('Модель готовит ответ…');
        answer=await ask([...prior,prompt]);
      }
      signal.throwIfAborted();
      if(Date.now()>=expires)return end();
      setHistory(old=>[...old,{text:task,documents:files.map(f=>f.name),prompt,answer,restoration,protectedValues,deck,review,routing:receipt}]);
      setText('');setFiles([]);setProfile('auto');
    }catch(e){if(!signal.aborted)setError(e.message);}
    finally{if(active.current===run){active.current=null;setStage('');}}
  }
  const disabled=budget.blocked||busy||!task.trim()||!model||!models.length||(privacy&&!target)||(requiredPrivacy&&!localOnly&&!!connection?.localModel);
  return <dialog ref={dialog} className="temp-chat" aria-label="Временный чат" onCancel={e=>{e.preventDefault();end();}}
    onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();e.stopPropagation();add(e.dataTransfer.files);}}>
    <header>
      <Clock3 size={19}/><strong>Временный чат</strong>
      <small role="timer">Осталось {remaining} мин</small>
      <button className="quick-icon-button" aria-label="Закрыть и очистить" title="Закрыть и очистить" onClick={end}><X size={20}/></button>
    </header>
    <div className="temp-body" ref={list} tabIndex={0}>
      {!history.length?<div className="temp-welcome"><Clock3 size={34}/><h2>Чат на один час</h2>
        <p>Переписка и текст файлов останутся во вкладке до закрытия чата, перезагрузки или истечения часа. В истории, поиске и библиотеке они не появятся.</p>
        <p>Документы, презентации, PDF и фото до {PRIVATE_FILE_LIMIT_MIB} МиБ на файл. Для чтения свыше 100 000 знаков по частям включите обезличивание.</p>
        <p>Модель получит текст и до 20 последних пар сообщений. Выберите модель и режим обезличивания до первого сообщения.</p>
        {routing&&<>
          <p>Для каждого сообщения модель выбирается заново.{routing.trusted_only&&' Только доверенные модели.'}</p>
          <FailoverOption checked={failover} busy={busy} onChange={setFailover}/>
        </>}
      </div>:history.map((turn,i)=><div className="temp-turn" key={i}>
        <div className="user-bubble">{turn.text}{turn.documents.length>0&&<small>{turn.documents.join(' · ')}</small>}</div>
        {turn.routing&&<RouteReceipt route={turn.routing}/>}
        <Markdown text={turn.answer} sourceUrls={privacy?new Set():undefined}/>
        <PrivateReview api={api} review={turn.review}/>
        <PrivateDeck deck={turn.deck}/>
        {turn.restoration&&<small className="muted">{turn.restoration}</small>}
      </div>)}
    </div>
    <form onSubmit={send} autoComplete="off">
      <small>В журнале останутся учётная запись, время, модель, статус и длительность. Расход токенов учитывается. У провайдера свои сроки хранения.</small>
      {error&&<p role="alert" className="quick-action-error">{error}</p>}
      {busy&&<p role="status">{stage}</p>}
      {!models.length ? <small>Нет разрешённых моделей. Обратитесь к администратору.</small>
        : privacy&&<small>{localOnly?(target?'Анализ на локальном сервере aiagent':'Нет доверенной локальной модели.'):requiredPrivacy&&connection?.localModel?'Для обязательного обезличивания нужна серверная модель.':connection?target?'Обезличит исходный текст и восстановит данные · '+target+' · '+(connection.origin||connection.localAddress)+
        (connection.verifyTLS===false?' · Проверка сертификата отключена':''):'Для обезличивания выберите доверенную модель в подключениях.':'Проверяю подключение для обезличивания…'}</small>}
      <div className="temp-input">
        {!!files.length&&<div className="temp-files">{files.map((f,i)=><button type="button" disabled={busy} key={i}
          onClick={()=>setFiles(files.filter((_,k)=>k!==i))}>{f.name}<X size={14}/></button>)}</div>}
        {offerProfile&&<PresentationProfile value={profile} choose={setProfile} disabled={busy}/>}
        <textarea autoFocus spellCheck={false} aria-label="Временное сообщение" placeholder="Напишите сообщение или перетащите файл…"
          rows={2} maxLength={100000} disabled={busy} value={text} onChange={e=>setText(e.target.value)}
          onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();if(!disabled)e.currentTarget.form.requestSubmit();}}}/>
        <div className="temp-tools">
          <input type="file" ref={picker} accept={PRIVATE_FILE_ACCEPT} multiple hidden onChange={e=>{add(e.target.files);e.target.value='';}}/>
          <button type="button" aria-label="Прикрепить документ, PDF или фото" title={'До '+PRIVATE_FILE_LIMIT_MIB+' МиБ на файл'} className="quick-icon-button" disabled={busy} onClick={()=>picker.current.click()}><Paperclip size={18}/></button>
          <button type="button" className="temp-mask" aria-pressed={privacy} disabled={requiredPrivacy||localOnly||busy||!!history.length}
            title="Выберите до первого сообщения" onClick={()=>{setConnection(null);setError('');setPrivacy(v=>!v);}}>
            <LockKeyhole size={15}/>{localOnly?'Локально':privacy?'Обезличивание включено':history.length?'Без обезличивания':'Обезличить'}</button>
          {effort&&<ReasoningMenu control={effort} disabled={busy} onChange={setThinking}/>}
          <select aria-label="Модель временного чата" value={selection} disabled={busy||!!history.length}
            onChange={e=>{setSelection(e.target.value);setError('');}}>
            <optgroup label="Автоматический выбор">
              {Object.entries(priorities).map(([id,label])=><option key={id} value={'auto/'+id}>Авто · {label}</option>)}
            </optgroup>
            <optgroup label="Выбрать вручную">{models.map(m=><option key={m} value={m}>{m}{workspace.reasoning_options?.[m]?.length?' · рассуждение':''}</option>)}</optgroup>
          </select>
          {busy?<button type="button" aria-label="Остановить" className="button primary" onClick={()=>active.current?.controller.abort()}><Square size={15}/></button>:
            <button type="submit" className="button primary" aria-label="Отправить временное сообщение" disabled={disabled}><ArrowUp size={18}/></button>}
        </div>
      </div>
    </form>
    <TokenBudget budget={budget} estimate={estimate} calls={serverMask?3:1} serverMask={serverMask} hasFiles={!!files.length} withoutFiles={withoutFiles}/>
  </dialog>;
}
