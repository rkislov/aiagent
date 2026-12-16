import React,{useEffect,useState} from 'react';
import {ArrowUpRight, CheckCircle2, Loader2, X} from 'lucide-react';
import {stageLabels,skillLabel} from './SkillActivity';

export function useContinuations(api,enabled){
  const [rows,setRows]=useState([]);
  useEffect(()=>{
    if(!enabled)return;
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
  },[api,enabled]);

  async function seen(id){
    if(!id)return;
    setRows(current=>current.filter(row=>row.run_id!==id));
    try{await api('/chat/runs/'+id+'/seen',{method:'POST',body:'{}'});}catch{/* A later refresh will reconcile the list. */}
  }
  return [rows,seen];
}

export default function Continuations({rows,sessions,onOpen,onSeen}){
  if(!rows.length)return null;
  return <section className="chat-continuations" aria-label="Запуски в фоне">
    {rows.map(row=>{
      const session=sessions.find(item=>item.scope===row.scope&&item.id===row.id&&(item.scope==='conversation'||row.agent===item.agent));
      const label=row.done?(row.outcome==='error'?'Ошибка':row.outcome==='cancelled'?'Остановлено':'Результат готов'):
        stageLabels[row.phase]||skillLabel(row.phase);
      return <div key={row.run_id}>
        {row.done?<CheckCircle2 size={17}/>:<Loader2 className="animate-spin" size={17}/>}
        <button type="button" onClick={()=>onOpen(row)}>
          <span><strong>{label}</strong> · {session?.title||'Диалог от '+new Date(row.started).toLocaleTimeString('ru-RU')}</span>
          <b>{row.done?'Открыть':'Вернуться'} <ArrowUpRight size={15}/></b>
        </button>
        {row.done&&<button type="button" title="Скрыть уведомление" onClick={()=>onSeen(row.run_id)}><X size={15}/></button>}
      </div>;
    })}
  </section>;
}
