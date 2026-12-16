import React, {useEffect, useRef, useState} from 'react';
import {History, RotateCcw, X} from 'lucide-react';

const labels={
  instructions:'Инструкции', model:'Модель', title:'Отображаемое имя', description:'Когда применять',
  name:'Имя', skills:'Инструменты', guides:'Навыки Markdown', confirmation_required:'Подтверждения',
  subagents:'Помощники', skill_models:'Модели инструментов', mcp_tools:'Инструменты MCP', max_steps:'Лимит шагов',
  'always-apply':'Применять всегда', memory:'Память', template_id:'Шаблон',
};

function format(value){
  if(typeof value==='boolean')return value?'Да':'Нет';
  if(Array.isArray(value))return value.join(', ')||'—';
  if(value && typeof value==='object')return Object.keys(value).sort().map(key=>key+' — '+value[key]).join('\n')||'—';
  return String(value??'')||'—';
}

function compare(previous, draft){
  return Object.keys(labels).filter(key=>{
    if(key==='subagents')return format(previous[key]||{})!==format(draft[key]||{});
    const a=previous[key], b=draft[key];
    return typeof a==='object' && typeof b==='object' ? format(a)!==format(b) : a!==b;
  });
}

const date=new Intl.DateTimeFormat('ru-RU',{dateStyle:'medium',timeStyle:'short'});

export default function StudioVersions({api, path, history, draft, initial, onRestore, onClose}){
  const dialog=useRef(null);
  const [entries,setEntries]=useState(history.versions);
  const [more,setMore]=useState(history.more);
  const [selected,setSelected]=useState(history.current);
  const [definition,setDefinition]=useState(initial);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const dirty=compare(initial,draft).length>0;
  const changes=compare(definition,draft);
  useEffect(()=>{dialog.current.showModal();},[]);
  async function load(number, older=false){
    setError('');setBusy(true);
    try {
      const result=await api(path+'/versions?'+(older?'before':'number')+'='+number);
      if(result.current!==history.current)throw Error('Запись уже обновлена. Откройте редактор заново.');
      if(older){
        setEntries(rows=>[...rows,...result.versions]);setMore(result.more);
      }else{
        setDefinition(result.definition);setSelected(number);
      }
    } catch(e){setError(e.message);} finally {setBusy(false);}
  }
  return <dialog ref={dialog} onCancel={onClose} aria-label="История версий" className="template-dialog studio-versions">
    <button className="template-close" type="button" aria-label="Закрыть историю" onClick={onClose}><X size={18}/></button>
    <h2><History size={19}/>История версий</h2>
    <small>{initial.title||initial.name} · Сохранена версия {history.current}</small>
    <div className="version-grid">
      <nav aria-label="Сохранённые версии">
        {entries.map(item=><button type="button" key={item.number} disabled={busy} aria-pressed={selected===item.number}
          onClick={()=>load(item.number)}>
          <strong>Версия {item.number}{item.number===history.current?' · текущая':''}</strong>
          <time dateTime={item.created}>{date.format(new Date(item.created))}</time>
          <small>{item.author}</small>
        </button>)}
        {more&&<button type="button" disabled={busy} onClick={()=>load(entries.at(-1).number,true)}>Показать ещё</button>}
      </nav>
      <section key={selected} aria-busy={busy}>
        {error&&<p role="alert">{error}</p>}
        {changes.length?<><h3>Отличия от {dirty?'черновика':'текущей версии'}</h3>
          {changes.map(key=><div key={key} className="version-field">
            <strong>{labels[key]}</strong>
            <div><small>Версия {selected}</small><pre>{format(definition[key])}</pre></div>
            <div><small>{dirty?'Черновик':'Сейчас'}</small><pre>{format(draft[key])}</pre></div>
          </div>)}</>:<>
          <h3>{entries.length>1?'Выберите другую версию для сравнения':'Пока сохранена одна версия'}</h3>
          <p>Текст и настройки совпадают с {dirty?'черновиком':'текущей версией'}.</p>
          <pre>{definition.instructions}</pre></>}
      </section>
    </div>
    <div className="studio-row">
      <small>Проверьте восстановленные настройки перед сохранением. Публикация останется прежней.</small>
      <button type="button" className="button primary" disabled={!changes.length||busy||!!error}
        onClick={()=>onRestore(definition,selected)}><RotateCcw size={15}/>Восстановить в редакторе</button>
    </div>
  </dialog>;
}
