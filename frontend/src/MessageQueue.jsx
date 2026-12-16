import React from 'react';
import {Check, ListOrdered, Pause, Pencil, Play, X} from 'lucide-react';

export default function MessageQueue({queue, dispatch, sending}) {
  const {items, paused, edit} = queue;
  if (!items.length) return null;
  const save = () => dispatch({type:'save'});
  const cancel = () => dispatch({type:'edit'});
  return <section className="message-queue" aria-label="Очередь сообщений">
    <header>
      <ListOrdered size={16}/>
      <strong aria-live="polite">В очереди · {items.length}</strong>
      <button type="button" disabled={!!edit} onClick={()=>dispatch({type:paused?'resume':'pause'})}>
        {paused?<><Play size={14}/>Продолжить</>:<><Pause size={14}/>Пауза</>}
      </button>
    </header>
    <div>
      {items.map(({id,text},i)=>edit?.id===id ?
        <div key={id} className="queue-row">
          <textarea aria-label="Изменить сообщение" rows={2} autoFocus value={edit.text}
            onChange={e=>dispatch({type:'draft',text:e.target.value})}
            onKeyDown={e=>{
              if(e.key==='Escape')cancel();
              if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();save();}
            }}/>
          <button type="button" aria-label="Сохранить сообщение" disabled={!edit.text.trim()||edit.text.trim().length>100000} onClick={save}><Check size={17}/></button>
          <button type="button" aria-label="Отменить изменение" onClick={cancel}><X size={17}/></button>
        </div> :
        <div key={id} className="queue-row">
          <span>{i+1}</span><span title={text}>{text}</span>
          <button type="button" disabled={!!edit||id===sending} aria-label={'Изменить сообщение '+(i+1)} onClick={()=>dispatch({type:'edit',id})}><Pencil size={15}/></button>
          <button type="button" disabled={id===sending} aria-label={'Удалить сообщение '+(i+1)} onClick={()=>dispatch({type:'remove',id})}><X size={16}/></button>
        </div>)}
    </div>
    {edit ? <small>Отправка приостановлена до конца правки</small> :
      paused && <small>Очередь на паузе · проверьте сообщения перед продолжением</small>}
  </section>;
}
