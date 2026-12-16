import React,{useEffect,useId,useLayoutEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {ArrowUpRight, CheckCircle2, ChevronDown, CircleAlert, CircleStop, Clock3, Download, Loader2, ShieldCheck, X} from 'lucide-react';
import {backgroundRows, runDuration, runFiles, runStatus} from './background-runs';
import {useComposerPopup} from './useComposerPopup';

export function useContinuations(api, enabled, busy) {
  const [rows,setRows]=useState([]);
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    if(!enabled){setRows([]);return;}
    const controller=new AbortController();
    let timer,loading=false;
    async function refresh(){
      if(loading||controller.signal.aborted)return;
      loading=true;
      clearTimeout(timer);
      let next=15000;
      try{
        const data=await api('/chat/continuations',{signal:controller.signal,cache:'no-store'});
        if(!controller.signal.aborted)setRows(data);
        if(data.some(r=>!r.done))next=3000;
      }catch{next=8000;}
      finally{
        loading=false;
        if(!controller.signal.aborted)timer=setTimeout(refresh,next);
      }
    }
    refresh();
    window.addEventListener('focus',refresh);
    window.addEventListener('online',refresh);
    return ()=>{clearTimeout(timer);controller.abort();window.removeEventListener('focus',refresh);window.removeEventListener('online',refresh);};
  },[api,enabled,busy,revision]);

  async function seen(id){
    if(!id)return;
    try{
      await api('/chat/runs/'+id+'/seen',{method:'POST',body:'{}'});
      setRows(current=>current.filter(row=>row.run_id!==id));
      return true;
    } catch {return false;}
    finally {setRevision(v=>v+1);}
  }
  async function stop(id) {
    try {await api('/chat/runs/'+id+'/cancel',{method:'POST',body:'{}'});}
    finally {setRevision(v=>v+1);}
  }
  return [rows,seen,stop];
}

const startTime=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
const icons={ready:CheckCircle2,running:Loader2,queued:Clock3,waiting:ShieldCheck,cancelled:CircleStop};

function RunStatus({row}) {
  const [state,label]=runStatus(row);
  const Icon=icons[state]||CircleAlert;
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{
    if(row.done)return;
    const timer=setInterval(()=>setNow(Date.now()),1000);
    return ()=>clearInterval(timer);
  },[row.done]);
  const duration=runDuration(row.started,row.done?row.finished:now);
  return <span className="bg-run-status" data-state={state}>
    <Icon size={15} aria-hidden="true"/><span>{label}</span>
    {duration&&<time title="Длительность">{duration}</time>}
  </span>;
}

function RunItem({row,sessions,busy,onOpen,onSeen,onStop}) {
  const [stopping,setStopping]=useState(false);
  const [error,setError]=useState('');
  const session=sessions.find(item=>item.scope===row.scope&&item.id===row.id&&(item.scope==='conversation'||row.agent===item.agent));
  const title=session?.title||'Диалог от '+startTime.format(row.started);
  const files=runFiles(row);
  async function stop(){
    setError('');setStopping(true);
    try {await onStop(row.run_id);}
    catch {setError('Не удалось остановить задание. Проверьте его статус.');setStopping(false);}
  }
  return <li className="bg-run-item">
    <div className="bg-run-heading">
      <strong title={title}>{title}</strong>
      {session?.title&&<time>{startTime.format(row.started)}</time>}
      {row.done&&<button type="button" className="bg-run-icon" title="Скрыть уведомление"
        aria-label={'Скрыть уведомление · '+title} onClick={async()=>{
          if(!await onSeen(row.run_id))setError('Не удалось скрыть уведомление.');
        }}><X size={14}/></button>}
    </div>
    <div className="bg-run-actions">
      <RunStatus row={row}/>
      {!row.done&&<button disabled={stopping} type="button" className="bg-run-stop" onClick={stop}
        title="Остановить задание" aria-label={'Остановить задание · '+title}>
        <CircleStop size={14}/>{stopping?'Останавливаю':'Стоп'}
      </button>}
      <button type="button" className="bg-run-open" disabled={busy} onClick={()=>onOpen(row)}>
        {row.done?'Открыть':'Вернуться'}<ArrowUpRight size={14}/>
      </button>
    </div>
    {row.done&&row.outcome==='interrupted'&&<small>Откройте диалог и проверьте, что успел сделать агент, прежде чем повторить запрос.</small>}
    {error&&<small role="alert">{error}</small>}
    {files.map(file=><a key={file.id} href={file.url} download={file.id==='report'||file.name} title={'Скачать '+file.name}>
      <Download size={14}/><span>{file.name}</span>
    </a>)}
  </li>;
}

export default function Continuations({rows,sessions,onOpen,onSeen,onStop,busy=false,currentSession}) {
  const [expanded,setExpanded]=useState(false);
  const trigger=useRef(null),popup=useRef(null),id=useId();
  const items=backgroundRows(rows,busy,currentSession);
  const first=items[0],open=expanded&&!!first;
  useComposerPopup(trigger,popup,open);
  useEffect(()=>{if(!first)setExpanded(false);},[first]);
  function close(){
    setExpanded(false);
    trigger.current?.focus({preventScroll:true});
  }
  useLayoutEffect(()=>{
    if(!open)return;
    popup.current.focus({preventScroll:true});
    function outside(e) {
      if(!popup.current?.contains(e.target)&&!trigger.current?.contains(e.target))setExpanded(false);
    }
    document.addEventListener('pointerdown',outside);
    document.addEventListener('focusin',outside);
    return ()=>{
      document.removeEventListener('pointerdown',outside);
      document.removeEventListener('focusin',outside);
    };
  },[open]);
  if(!first)return null;
  return <section className="bg-runs" aria-label="Запуски в фоне">
    <button type="button" ref={trigger} aria-haspopup="dialog" aria-expanded={open} aria-controls={open?id:undefined}
      className="bg-run-trigger" onClick={()=>setExpanded(!open)}>
      <strong>Задания <span>{items.length}</span></strong>
      <RunStatus row={first}/>
      <ChevronDown size={14} aria-hidden="true"/>
    </button>
    {open&&createPortal(<div className="bg-run-list" ref={popup} role="dialog" id={id} tabIndex={-1} aria-label="Фоновые задания"
      onKeyDown={e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();}}}>
      <header><strong>Фоновые задания</strong>
        <button type="button" className="bg-run-icon" aria-label="Закрыть список заданий" onClick={close}><X size={16}/></button>
      </header>
      {busy&&<small>Чтобы открыть другой диалог, оставьте текущее задание в фоне.</small>}
      <ul>{items.map(row=><RunItem key={row.run_id} row={row} sessions={sessions} busy={busy}
        onOpen={item=>{close();onOpen(item);}} onSeen={onSeen} onStop={onStop}/>)}</ul>
    </div>,document.body)}
  </section>;
}
