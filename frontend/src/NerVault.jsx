import React,{useEffect,useRef,useState} from 'react';
import {LockKeyhole,ShieldCheck,CloudUpload} from 'lucide-react';
import {createVault,openVault,sealVault} from './ner-vault';

const path='/model-center/ner/vault';
const fresh={cache:'no-store'};
const message='Открытие набора заменит текущую разметку в этой вкладке. Продолжить?';

export function useNerVault({api,active,rows,index,replace}){
  const [meta,setMeta]=useState(null);
  const [session,setSession]=useState(null);
  const [saved,setSaved]=useState(null);
  const [action,setAction]=useState('');
  const [error,setError]=useState('');
  const [retry,setRetry]=useState(0);
  const [expanded,setExpanded]=useState(false);
  const controller=useRef(null);
  const dirty=!!session && (saved?.rows!==rows||saved?.index!==index);
  useEffect(()=>{
    if(!active||meta)return;
    const c=new AbortController();
    api(path,{...fresh,signal:c.signal}).then(data=>{
      if(!c.signal.aborted){setMeta(data);setError('');}
    }).catch(e=>{if(!c.signal.aborted)setError(e.message);});
    return ()=>c.abort();
  },[active,meta,api,retry]);
  useEffect(()=>()=>controller.current?.abort(),[]);

  async function run(label,fn){
    if(controller.current)return;
    const c=new AbortController();
    controller.current=c;
    setError('');setAction(label);
    try{await fn(c.signal);}
    catch(e){if(!c.signal.aborted)setError(e.message);}
    finally{controller.current=null;setAction('');}
  }
  async function write(keys,signal){
    const body=await sealVault(keys,meta,rows,index);
    signal.throwIfAborted();
    const receipt=await api(path,{...fresh,method:'PUT',body:JSON.stringify(body),signal});
    if(receipt.revision!==body.revision)throw Error('Сервер не подтвердил сохранение.');
    setMeta({owner:meta.owner,...receipt});
    setSaved({rows,index});
    setSession(keys);
    setExpanded(false);
  }
  function save(){return run('Сохраняю…',signal=>write(session,signal));}
  useEffect(()=>{
    if(!dirty||error||action)return;
    const timer=setTimeout(save,750);
    return ()=>clearTimeout(timer);
  },[dirty,rows,index,action,error,meta,session]);

  function unlock(e){
    e.preventDefault();
    const form=e.currentTarget;
    const password=form.elements.phrase.value;
    const again=form.elements.repeat?.value;
    form.reset();
    if(!meta.revision && password!==again){setError('Парольные фразы не совпадают.');return;}
    if(meta.revision && rows.length && !confirm(message))return;
    run(meta.revision?'Открываю…':'Создаю…',async signal=>{
      if(!meta.revision)return write(await createVault(password),signal);
      const envelope=await api(path+'?data=true',{...fresh,signal});
      const data=await openVault(password,envelope);
      signal.throwIfAborted();
      setMeta({owner:envelope.owner,revision:envelope.revision,updated:envelope.updated});
      setSession(data.session);
      setSaved({rows:data.rows,index:data.index});
      replace(data.rows,data.index);
      setExpanded(false);
    });
  }
  function close(){
    if(dirty&&!confirm('Несохранённые изменения в этой вкладке будут потеряны. Закрыть набор?'))return;
    setSession(null);setSaved(null);setMeta(null);setError('');setExpanded(false);
    replace([],0);
  }
  function remove(){
    if(!confirm('Удалить зашифрованный набор с сервера? Восстановить его не получится. Опубликованная модель не изменится.'))return;
    run('Удаляю…',async signal=>{
      await api(path+'/remove',{...fresh,method:'POST',body:JSON.stringify({revision:meta.revision}),signal});
      if(session)replace([],0);
      setMeta(null);setSession(null);setSaved(null);setExpanded(false);
    });
  }
  const exists=!!meta?.revision;
  const title=session?'Личный набор':exists?'Набор зашифрован':'Сохранение на сервере';
  const date=exists?new Date(meta.updated*1000).toLocaleString('ru-RU'):'';
  const note=session?(dirty?'Есть несохранённые изменения':'Сохранено · '+date)
    :exists?'Последнее сохранение · '+date:'Без хранилища разметка останется только в этой вкладке.';
  function panel(busy){
    const disabled=busy||!!action;
    return <section className="ner-vault mc-card ner-card">
      <div className="ner-line">
        {session?<ShieldCheck size={19}/>:<LockKeyhole size={18}/>}
        <div><h2>{title}</h2><small role="status">{action||note}</small></div>
        {meta && <button className="button secondary" disabled={disabled} onClick={()=>setExpanded(!expanded)}>
          {expanded?'Свернуть':session?'Управлять':exists?'Открыть набор':'Включить'}</button>}
        {!meta&&error&&<button className="ner-link" onClick={()=>setRetry(retry+1)}>Повторить</button>}
      </div>
      {error&&<p role="alert">{error}</p>}
      {session&&dirty&&<button className="ner-link" disabled={disabled} onClick={save}>Сохранить сейчас</button>}
      {expanded && <>
        {!session?<form onSubmit={unlock}>
          <small>{exists?'Введите фразу для расшифровки в этом браузере.':'Текст, имена файлов и метки шифруются в браузере. Фраза не передаётся на сервер. Если её потерять, восстановить набор не получится.'}</small>
          <input required name="phrase" type="password" autoComplete="off" placeholder="Парольная фраза" aria-label="Парольная фраза набора" minLength={12} disabled={disabled}/>
          {!exists&&<input required name="repeat" type="password" autoComplete="off" placeholder="Повторите фразу" aria-label="Повторите фразу набора" minLength={12} disabled={disabled}/>}
          <button type="submit" className="button primary" disabled={disabled}><CloudUpload size={15}/>{exists?'Расшифровать':'Включить автосохранение'}</button>
        </form>:<>
          <small>Текст и разметка сохраняются автоматически. Исходные файлы и текст до разметки не загружаются. Закройте набор перед сменой пользователя.</small>
          <button className="button secondary" disabled={disabled} onClick={close}>Закрыть набор</button>
        </>}
        {exists&&<button className="ner-link" disabled={disabled} onClick={remove}>Удалить набор с сервера</button>}
      </>}
    </section>;
  }
  return {panel,unlocked:!!session,dirty,busy:!!action && action!=='Сохраняю…',saving:!!action};
}
