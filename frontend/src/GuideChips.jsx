import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {NotebookText,X} from 'lucide-react';

function GuidePreview({api,guide,close}) {
  const dialog=useRef(null);
  const [detail,setDetail]=useState(null), [error,setError]=useState('');
  useEffect(()=>{
    const el=dialog.current;
    el.showModal();
    const controller=new AbortController();
    api('/chat/guides/'+encodeURIComponent(guide.name),{signal:controller.signal,cache:'no-store'})
      .then(data=>{
        if(controller.signal.aborted)return;
        if(data.instruction_hash!==guide.instruction_hash){
          setError('Инструкция изменилась. Обновите страницу и выберите навык заново.');
        }else setDetail(data);
      })
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>{controller.abort();el.close();};
  },[api,guide]);
  return createPortal(<dialog className="guide-preview" ref={dialog} onCancel={close}
    aria-label="Инструкция для одного запроса">
    <header>
      <NotebookText size={18}/><strong>{guide.title||guide.name}</strong>
      <button type="button" onClick={close} aria-label="Закрыть инструкцию"><X size={17}/></button>
    </header>
    <p>{guide.author?'Автор · '+guide.author:guide.builtin?'Встроенный навык':'Личный навык'} · Только для этого запроса</p>
    {error?<p role="alert">{error}</p>:detail?<pre tabIndex={0}>{detail.instructions}</pre>:<p role="status">Загружаю инструкцию…</p>}
    <footer>Основная модель получит текст инструкции вместе с заданием. Права на инструменты останутся прежними.</footer>
  </dialog>,document.body);
}

export default function GuideChips({api,guides,disabled,remove}) {
  const [preview,setPreview]=useState(null);
  return <>
    {guides.map(guide=>{
      const title=guide.title||guide.name;
      return <span className="composer-agent guide-chip" key={guide.name}>
        <button type="button" disabled={disabled} title={'Показать инструкцию · '+title}
          aria-label={'Посмотреть навык · '+title} onClick={()=>setPreview(guide)}>
          <NotebookText size={14}/><strong>{title}</strong>
        </button>
        <button type="button" disabled={disabled} aria-label={'Убрать навык · '+title} onClick={()=>remove(guide.name)}>
          <X size={14}/>
        </button>
      </span>;
    })}
    {preview&&<GuidePreview api={api} guide={preview} close={()=>setPreview(null)}/>}
  </>;
}
