import React, {useEffect, useRef, useState} from 'react';
import {ArrowLeft, BookOpen, Copy, History, Pencil, Plus, Star, Users, Trash2, X} from 'lucide-react';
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
  const [catalog,setCatalog]=useState({groups:[],shared:[],owned:{}});
  const [sharing,setSharing]=useState(null), [scope,setScope]=useState('');
  function back(){setSharing(null);setEdit(null);setVersions(null);setItem(null);setValues(new Map());setError('');}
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
      const [rows,team]=await Promise.all([api('/prompts'),api('/prompt-sharing',{cache:'no-store'})]);
      setList(rows);setCatalog(team);
      if(request.query){
        const exact=[...rows,...samples].find(row=>row.command===request.query);
        const shared=team.shared.filter(row=>row.command===request.query);
        if(exact)choose(exact);
        else if(shared.length===1)choose(shared[0]);
      }
    });
  },[]);
  const rows=[...(list||[])].sort((a,b)=>Number(b.pinned)-Number(a.pinned));
  const examples=samples.filter(s=>!rows.some(r=>r.command===s.command));
  const sources=[['','Все',[...rows,...catalog.shared,...examples]],['mine','Мои',rows],
    ['team','Командные',catalog.shared],['examples','Примеры',examples]];
  const all=sources.find(([id])=>scope===id)[2];
  const categories=[...new Set(all.map(r=>r.category).filter(Boolean))].sort();
  const matches=all.filter(r=>(!category||category===r.category)&&[r.title,r.command,r.text,r.author||''].some(s=>s.toLowerCase().includes(query.trim().toLowerCase().replace(/^\//,''))));
  function description(row){
    const publication=catalog.owned[row.id];
    const parts=[row.command&&'/'+row.command,row.category];
    if(row.author)parts.push('От '+row.author);
    parts.push(row.id?'Версия '+row.version:'Пример');
    if(publication?.group_ids.length){
      parts.push(publication.version===row.version?'В группах':'В группах версия '+publication.version);
    }
    return parts.filter(Boolean).join(' · ');
  }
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
      setList([saved,...rows.filter(r=>r.id!==saved.id)]);setQuery('');setCategory('');setScope('');back();
    });
  }
  function remove(){
    if(!confirm(catalog.owned[edit.id]?'Закрыть доступ для групп и удалить промпт со всеми версиями?':'Удалить промпт и все его версии?'))return;
    attempt(async()=>{
      await api('/prompts/'+edit.id+'?version='+edit.version,{method:'DELETE'});
      setList(rows.filter(r=>r.id!==edit.id));setCategory('');back();
    });
  }
  function insert(event){
    event.preventDefault();
    if(!item.author){onInsert(item.template.render(values));return;}
    attempt(async()=>{
      const check=await api('/prompt-sharing/'+item.id,{cache:'no-store'});
      if(check.revision!==item.revision)throw Error('Промпт обновлён. Откройте библиотеку заново и проверьте новую версию.');
      onInsert(item.template.render(values));
    });
  }
  function publish(groups){
    attempt(async()=>{
      const {id,version}=sharing.row;
      const body=JSON.stringify({version,group_ids:groups,revision:catalog.owned[id]?.revision});
      const result=await api('/prompts/'+id+'/sharing',{method:'PUT',body});
      setCatalog({...catalog,owned:{...catalog.owned,[id]:result}});
      back();
    });
  }
  const grant=catalog.owned[sharing?.row.id];
  const sub=edit||item||sharing;
  return <dialog ref={dialog} onCancel={e=>{if(busy){e.preventDefault();return;}onClose();}} className="quick-actions-dialog prompt-library" aria-label="Библиотека промптов">
    <div className="studio-row"><h2><BookOpen size={19}/>{sharing?'Доступ для групп':item?item.title:edit?(edit.id?'Редактировать промпт':'Новый промпт'):'Библиотека промптов'}</h2>
      <button className="quick-icon-button" aria-label="Закрыть библиотеку" disabled={busy} onClick={onClose}><X size={19}/></button></div>
    {sub&&!request.action&&<button className="studio-link" disabled={busy} onClick={back}><ArrowLeft size={15}/>К списку</button>}
    {error&&<div className="quick-action-error" role="alert">{error}</div>}
    {sharing?<form onSubmit={e=>{e.preventDefault();publish(sharing.ids);}}>
      <div><strong>{sharing.row.title} · Версия {sharing.row.version}</strong>
        <output>{sharing.row.text}</output></div>
      <small>Коллеги увидят этот текст и ваш логин. Они смогут заполнить поля и вставить запрос в свой чат. Проверьте, что в шаблоне нет личных данных.</small>
      {grant?.group_ids.length>0&&<small>Сейчас доступна версия {grant.version}. Новые правки появятся у коллег после публикации.</small>}
      <fieldset className="prompt-groups" disabled={busy}><legend>Кому открыть доступ</legend>
        {catalog.groups.map(g=><label className="project-check" key={g.id}>
          <input type="checkbox" checked={sharing.ids.includes(g.id)} onChange={e=>setSharing({...sharing,
            ids:e.target.checked?[...sharing.ids,g.id]:sharing.ids.filter(id=>id!==g.id)})}/>{g.name}</label>)}
        {!catalog.groups.length&&<small>Нет доступных групп</small>}
      </fieldset>
      <div className="studio-row">
        <button className="button primary" disabled={busy||!sharing.ids.length}>Опубликовать версию {sharing.row.version}</button>
        {grant&&<button type="button" className="studio-link" disabled={busy} onClick={()=>publish([])}>Закрыть доступ всем</button>}
      </div>
    </form>:item?<form onSubmit={insert} autoComplete="off">
      {item.author&&<small>Командный промпт · {item.author} · Версия {item.version}</small>}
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
      <div className="prompt-pair"><input autoFocus type="search" aria-label="Найти промпт" placeholder="Текст, команда или автор" value={query} onChange={e=>setQuery(e.target.value)}/>
        <select aria-label="Категории промптов" value={category} onChange={e=>setCategory(e.target.value)}><option value="">Все категории</option>{categories.map(c=><option key={c}>{c}</option>)}</select></div>
      <div className="studio-row prompt-sources"><div role="group" aria-label="Источник промптов">
        {sources.map(([id,label,items])=><button type="button" key={id} aria-pressed={scope===id}
          onClick={()=>{setScope(id);setCategory('');}}>{label} <small>{items.length}</small></button>)}</div><button className="button primary" disabled={busy} onClick={()=>setEdit(empty)}><Plus size={16}/>Новый промпт</button></div>
      <div className="prompt-results">
      {list&&matches.map(row=><div key={row.id||row.command} className="prompt-entry">
        <button disabled={busy} onClick={()=>choose(row)}>
          <strong>{row.pinned&&<Star size={15}/>}{row.title}</strong>
          <small>{description(row)}</small>
        </button>
        {row.author?<span className="prompt-team"><Users size={15}/>Команда</span>:<>
          {row.id&&(catalog.groups.length>0||catalog.owned[row.id])&&<button className="quick-icon-button" disabled={busy}
            aria-label={'Доступ для групп · '+row.title} title="Доступ для групп"
            onClick={()=>setSharing({row,ids:catalog.owned[row.id]?.group_ids||[]})}><Users size={17}/></button>}
          <button className="quick-icon-button" disabled={busy} aria-label={(row.id?'Редактировать · ':'Создать свой по образцу · ')+row.title}
            title={row.id?'Редактировать':'Создать свой по образцу'} onClick={()=>setEdit(row)}>{row.id?<Pencil size={16}/>:<Copy size={16}/>}</button>
        </>}
      </div>)}
      {scope==='team'&&!catalog.shared.length?<p className="muted">Здесь появятся промпты, которыми коллеги поделились с вашими группами.</p>:null}
      {!list&&busy&&<p>Загружаю промпты…</p>}{!!list&&!matches.length&&(scope!=='team'||catalog.shared.length>0)&&<p>Промпты не найдены</p>}
      </div>
      <small>Введите / в чате, чтобы найти промпт по команде.</small>
    </>}
  </dialog>;
}
