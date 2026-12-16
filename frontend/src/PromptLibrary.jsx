import React, {useEffect, useRef, useState} from 'react';
import {ArrowLeft, BookOpen, Copy, History, Pencil, Plus, Star, Trash2, X} from 'lucide-react';
import {parseTemplate} from './prompt-fields';

const samples=[
  ['Проверить договор','договор','Документы','Проверь договор в интересах стороны «{{Сторона:Покупатель|Поставщик|Заказчик|Исполнитель}}». Особое внимание удели {{Что проверить}}. Для каждого замечания приведи точную цитату и номер пункта. Подготовь {{Результат:таблицу рисков|Word с исправлениями|краткую сводку}}.'],
  ['Сверить приложения','сверка','Документы','Сопоставь договор и приложения по {{Критерий:ценам и суммам|срокам|описанию товара}}. Для расхождений укажи оба источника. Отдельно отметь недостающие документы.'],
  ['Подготовить письмо','письмо','Почта','Напиши {{Стиль:деловое|дружелюбное|краткое}} письмо. Адресат — {{Кому}}. Цель — {{Задача}}. Предложи тему и текст. Письмо не отправляй.'],
  ['Составить сводку','сводка','Аналитика','Подготовь сводку по материалам за {{Период}} для {{Аудитория}}. Выдели решения, сроки, ответственных и открытые вопросы.']
].map(([title,command,category,text])=>({title,command,category,text,pinned:false}));
const empty={title:'',command:'',category:'',text:'',pinned:false};
const payload=({title,command,category,text,pinned})=>({title,command,category:category.trim(),text,pinned});
export const slashQuery=text=>/^\/[а-яёa-z0-9_-]*$/i.test(text)?text.slice(1).toLowerCase():null;

export default function PromptLibrary({api,request,onInsert,onClose,privateMode}){
  const dialog=useRef(null);
  const [list,setList]=useState(null), [query,setQuery]=useState(request.query||''), [category,setCategory]=useState('');
  const [edit,setEdit]=useState(null), [versions,setVersions]=useState(null), [item,setItem]=useState(null);
  const [values,setValues]=useState(new Map()), [error,setError]=useState(''), [busy,setBusy]=useState(false);
  function back(){setEdit(null);setVersions(null);setItem(null);setValues(new Map());setError('');}
  async function attempt(fn){
    setBusy(true);setError('');
    try {await fn();}catch(e){setError(e.message);}finally{setBusy(false);}
  }
  function choose(row){
    try{
      const template=parseTemplate(row.text);
      setValues(new Map(template.fields.map(([key,options])=>[key,options[0]||''])));
      setItem({...row,template});setError('');
    }catch(e){setError(e.message);}
  }
  useEffect(()=>{
    dialog.current.showModal();
    if(request.action){choose(request.action);return;}
    attempt(async()=>{
      const rows=await api('/prompts');setList(rows);
      if(request.query){
        const exact=[...rows,...samples].find(row=>row.command===request.query);
        if(exact)choose(exact);
      }
    });
  },[]);
  const rows=[...(list||[])].sort((a,b)=>Number(b.pinned)-Number(a.pinned));
  const all=[...rows,...samples.filter(s=>!rows.some(r=>r.command===s.command))];
  const categories=[...new Set(all.map(r=>r.category).filter(Boolean))].sort();
  const matches=all.filter(r=>(!category||category===r.category)&&[r.title,r.command,r.text].some(s=>s.toLowerCase().includes(query.trim().toLowerCase().replace(/^\//,''))));
  const change=part=>setEdit(d=>({...d,...part}));
  function save(event){
    event.preventDefault();
    attempt(async()=>{
      parseTemplate(edit.text);
      const data=payload(edit);
      const key=data.command.trim().replace(/^\//,'').toLowerCase();
      if(data.command.trim()&&!/^[а-яёa-z0-9_-]+$/.test(key))throw Error('Команда может содержать буквы, цифры, дефис и подчёркивание.');
      if(edit.id)data.version=edit.version;
      const saved=await api('/prompts'+(edit.id?'/'+edit.id:''),{method:edit.id?'PUT':'POST',body:JSON.stringify(data)});
      setList([saved,...rows.filter(r=>r.id!==saved.id)]);setQuery('');setCategory('');back();
    });
  }
  function remove(){
    if(!confirm('Удалить промпт и все его версии?'))return;
    attempt(async()=>{
      await api('/prompts/'+edit.id+'?version='+edit.version,{method:'DELETE'});
      setList(rows.filter(r=>r.id!==edit.id));setCategory('');back();
    });
  }
  const sub=edit||item;
  return <dialog ref={dialog} onCancel={e=>{if(busy){e.preventDefault();return;}onClose();}} className="quick-actions-dialog prompt-library" aria-label="Библиотека промптов">
    <div className="studio-row"><h2><BookOpen size={19}/>{item?item.title:edit?(edit.id?'Редактировать промпт':'Новый промпт'):'Библиотека промптов'}</h2>
      <button className="quick-icon-button" aria-label="Закрыть библиотеку" disabled={busy} onClick={onClose}><X size={19}/></button></div>
    {sub&&!request.action&&<button className="studio-link" disabled={busy} onClick={back}><ArrowLeft size={15}/>Все промпты</button>}
    {error&&<div className="quick-action-error" role="alert">{error}</div>}
    {item?<form onSubmit={e=>{e.preventDefault();onInsert(item.template.render(values));}} autoComplete="off">
      {item.template.fields.map(([name,options])=>{
        const props={required:true,value:values.get(name),onChange:e=>setValues(new Map(values).set(name,e.target.value))};
        return <label key={name}>{name}{options.length?<select {...props}>{options.map((v,i)=><option key={i}>{v}</option>)}</select>:<input {...props} spellCheck={!privateMode} maxLength={4000}/>}</label>;
      })}
      <label>Предпросмотр<output>{item.template.render(values)}</output></label>
      <small>{privateMode?'Приватный режим включён. ':''}Текст появится в поле ввода. Отправьте его после проверки.</small>
      <button className="button primary" disabled={[...values.values()].some(v=>!v.trim())||busy}>Вставить в чат</button>
    </form>:edit?<form onSubmit={save}>
      <label>Название<input autoFocus required value={edit.title} maxLength={100} onChange={e=>change({title:e.target.value})}/></label>
      <div className="prompt-pair">
        <label>Команда<input placeholder="/договор" value={edit.command} maxLength={50} pattern="/?[а-яА-ЯёЁa-zA-Z0-9_\-]*" onChange={e=>change({command:e.target.value})}/></label>
        <label>Категория<input list="prompt-categories" value={edit.category} maxLength={50} onChange={e=>change({category:e.target.value})}/></label>
        <datalist id="prompt-categories">{categories.map(c=><option key={c}>{c}</option>)}</datalist>
      </div>
      <label>Текст промпта<textarea required rows={6} maxLength={16000} value={edit.text} onChange={e=>change({text:e.target.value})}/></label>
      <small>{'Используйте {{Тема}} для ввода текста и {{Формат:Word|Таблица}} для списка. Шаблон и его версии хранятся на сервере. Заполняйте личные данные только при использовании.'}</small>
      <label className="project-check"><input type="checkbox" checked={edit.pinned} onChange={e=>change({pinned:e.target.checked})}/>Закрепить в начале списка</label>
      {versions&&<label>Восстановить в редакторе<select defaultValue="" onChange={e=>{const row=versions.find(v=>String(v.version)===e.target.value);if(row)change(payload(row));}}>
        <option value="" disabled>Выберите версию</option>{versions.map(v=><option key={v.version} value={v.version}>№ {v.version} · {new Date(v.created).toLocaleString('ru-RU')} · {v.title}</option>)}</select></label>}
      <div className="studio-row">
        <button className="button primary" disabled={busy||!edit.title.trim()||!edit.text.trim()}>Сохранить промпт</button>
        {edit.id&&<><button type="button" className="studio-link" disabled={busy} onClick={()=>attempt(async()=>setVersions(await api('/prompts/'+edit.id+'/versions')))}><History size={16}/>Версии · {edit.version}</button>
          <button type="button" className="quick-icon-button" aria-label="Удалить промпт" disabled={busy} onClick={remove}><Trash2 size={16}/></button></>}
      </div>
    </form>:<>
      <div className="prompt-pair"><input autoFocus type="search" aria-label="Найти промпт" placeholder="Поиск по тексту или команде" value={query} onChange={e=>setQuery(e.target.value)}/>
        <select aria-label="Категории промптов" value={category} onChange={e=>setCategory(e.target.value)}><option value="">Все категории</option>{categories.map(c=><option key={c}>{c}</option>)}</select></div>
      <div className="studio-row"><small>В чате введите / и нажмите Enter</small><button className="button primary" disabled={busy} onClick={()=>setEdit(empty)}><Plus size={16}/>Новый промпт</button></div>
      {list&&matches.map(row=><div key={row.id||row.command} className="prompt-entry">
        <button disabled={busy} onClick={()=>choose(row)}>
          <strong>{row.pinned&&<Star size={15}/>}{row.title}</strong>
          <small>{[row.command&&'/'+row.command,row.category,row.id?'Версия '+row.version:'Пример'].filter(Boolean).join(' · ')}</small>
        </button>
        <button className="quick-icon-button" disabled={busy} title={row.id?'Редактировать':'Создать свой по образцу'} onClick={()=>setEdit(row)}>{row.id?<Pencil size={16}/>:<Copy size={16}/>}</button>
      </div>)}
      {!list&&busy&&<p>Загружаю промпты…</p>}{!!list&&!matches.length&&<p>Промпты не найдены</p>}
    </>}
  </dialog>;
}
