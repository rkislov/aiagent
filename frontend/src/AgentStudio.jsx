import Subagents from './Subagents';
import React, {useEffect, useRef, useState} from 'react';
import StudioVersions from './StudioVersions';
import StudioTest from './StudioTest';
import {defaultExample,examples} from './studio-test';
import {FlaskConical, History, ArrowRight, BookOpen, Bot, Check, ChevronLeft, Code2, Download, FileText, Layers, Plus, Search, Settings2, Upload, X} from 'lucide-react';
import Markdown from './Markdown';
import MCPAgentTools from './MCPAgentTools';
import {exchangeTools, exchangeAvailability} from './exchange-tools';

const post = data => ({method:'POST', body:JSON.stringify(data)});
const agentId = '[a-z][a-z0-9_]{0,63}';
const guideId = '[a-z][a-z0-9_\\-]{0,63}';
const emptyGuide = {name:'', description:'', instructions:'', 'always-apply':false};

const labels = {
  git_repository:'Чтение Git-репозиториев',
  web_read:'Чтение сайтов', web_search:'Поиск в интернете', imap_read:'Почта IMAP', caldav_read:'Календарь CalDAV',
  rss_read:'Ленты RSS', garant_search:'Поиск в Гаранте', garant_info:'Карточка документа Гаранта', garant_excerpt:'Выдержка из Гаранта',
  office_read:'Чтение документов', office_create:'Создание документов', office_export_pdf:'Экспорт в PDF',
  office_edit:'Редактирование', office_compare:'Сравнение документов', office_redline:'Рецензирование Word',
  folder_search:'Поиск в умной папке', folder_analyze:'Анализ папки', knowledge_search:'Поиск в базе знаний',
  presentation_create:'Создание презентаций', image_generate:'Генерация изображений', dialog_search:'Поиск по диалогам',
  report_gen:'Подготовка отчёта', email_filter:'Разбор писем', save_report:'Сохранение отчёта', gmail_read:'Чтение Gmail',
  yandex_mail_read:'Яндекс Почта', mailru_mail_read:'Почта Mail.ru', reply_drafts:'Черновики ответов'
};
const skillTitle = name => exchangeTools[name]?.title || (Object.hasOwn(labels,name) ? labels[name] : name);

function Segments({values, value, onChange}) {
  return <div className="studio-tabs">{values.map(item =>
    <button key={item} type="button" aria-pressed={value === item} onClick={() => onChange(item)}>{item}</button>)}</div>;
}

function Library({workspace, draft, change, onClose, onNew}) {
  const panel = useRef(null);
  const [query, search] = useState('');
  const [tab, select] = useState('Все');
  useEffect(() => {panel.current.showModal();}, []);
  const rows = [...workspace.guides.map(item => ({...item, type:'Markdown'})), ...workspace.skills.map(item =>
    ({...item, type:workspace.builtin_skills.includes(item.name) ? 'Встроенные' : 'Python'}))];
  const isExchange = item => item.type === 'Встроенные' && !!exchangeTools[item.name];
  const tabs = ['Все','Markdown','Встроенные','Python'];
  if (rows.some(isExchange)) tabs.push('Exchange');
  const visible = rows.filter(item => (tab === 'Все' || tab === item.type || (tab === 'Exchange' && isExchange(item))) &&
    ((item.title||item.name)+' '+(item.author||'')+' '+skillTitle(item.name)+' '+item.description).toLowerCase().includes(query.trim().toLowerCase()));
  if (tab === 'Exchange') {
    const active = new Set(workspace.chat_connections?.filter(s => s.enabled).map(s => s.id));
    const rank = item => Number(active.has(exchangeTools[item.name].source));
    visible.sort((a,b) => rank(b) - rank(a));
  }
  function toggle(field, name, checked) {
    const patch = {[field]:checked ? draft[field].filter(x => x !== name) : [...draft[field],name]};
    if (checked && field === 'skills') {
      patch.confirmation_required = draft.confirmation_required.filter(x => x !== name);
      patch.skill_models = {...draft.skill_models};
      delete patch.skill_models[name];
    }
    change(patch);
  }
  return <dialog className="template-dialog studio-library" ref={panel} onCancel={onClose} aria-label="Библиотека навыков">
    <button type="button" className="template-close" onClick={onClose} aria-label="Закрыть"><X size={18}/></button>
    <h2>Библиотека навыков</h2>
    <label className="template-search"><Search size={17}/><input autoFocus type="search" placeholder="Поиск по названию или описанию" value={query} onChange={e => search(e.target.value)}/></label>
    <Segments values={tabs} value={tab} onChange={select}/>
    <div className="studio-results">
      {visible.map(({name, title, author, type, description}) => {
        const field = type === 'Markdown' ? 'guides' : 'skills';
        const checked = draft[field].includes(name);
        const availability = type === 'Встроенные' && exchangeAvailability(name, workspace.chat_connections);
        return <button type="button" key={field+name} aria-pressed={checked} className="studio-pick" onClick={() => toggle(field, name, checked)}>
          <span><small>{type}{author?' · '+author:''}{availability ? ' · '+availability : type!=='Markdown' && skillTitle(name)!==name ? ' · '+name:''}</small>
            <strong>{type==='Markdown'?(title||name):skillTitle(name)}</strong><small>{description}</small></span>
          {checked ? <Check size={18}/> : <Plus size={18}/>}</button>;
      })}
      {!visible.length && <p className="muted">Ничего не найдено</p>}
    </div>
    <div className="studio-row"><button type="button" className="button secondary" onClick={onNew}><Plus size={15}/>Создать навык</button>
      <button type="button" className="button primary" onClick={onClose}>Готово · {draft.guides.length + draft.skills.length}</button></div>
  </dialog>;
}

function Attachments({draft, workspace, change, api, openLibrary, createGuide}) {
  const {skills, guides, confirmation_required: required, skill_models: models} = draft;
  function detach(name) {
    const skill_models = {...models};
    delete skill_models[name];
    change({skills:skills.filter(x=>x!==name), confirmation_required:required.filter(x=>x!==name), skill_models});
  }
  return <section className="studio-card">
    <div className="studio-row"><h2><Layers size={18}/>Навыки</h2>
      <button type="button" className="button secondary" onClick={openLibrary}><Plus size={16}/>Добавить</button></div>
    {!skills.length && !guides.length && <button className="studio-empty" onClick={openLibrary} type="button">
      <BookOpen size={24}/><strong>Открыть библиотеку</strong><small>Выберите готовые инструменты или инструкции</small></button>}
    {guides.map(name => {
      const guide = workspace.guides.find(g=>g.name===name);
      return <div className="studio-item" key={name}><span><FileText size={16}/><strong>{guide?.author?guide.title+' · '+guide.author:name}</strong>
        <button type="button" aria-label={'Отключить '+name} onClick={()=>change({guides:guides.filter(x=>x!==name)})}><X size={16}/></button></span>
        <small>{guide ? guide.description : 'Навык не найден'} · {guide?.['always-apply'] ? 'Всегда' : 'По запросу модели'}</small></div>;
    })}
    {skills.some(name=>exchangeTools[name]) && <small>В чате вы выбираете разрешённые действия Exchange один раз на каждое задание.</small>}
    {skills.map(name=><div className="studio-item" key={name}><span><Code2 size={16}/><strong title={name}>{skillTitle(name)}</strong>
      <button type="button" aria-label={'Отключить '+name} onClick={()=>detach(name)}><X size={16}/></button></span>
      <small>{workspace.skills.find(s=>s.name===name)?.description || 'Навык не найден'}</small>
      {!exchangeTools[name]?.write &&
      <details open={required.includes(name) || !!models[name]}><summary>Параметры навыка</summary>
        {!exchangeTools[name] && !['image_generate','office_create'].includes(name) && <label className="checkbox-label">
          <input type="checkbox" checked={required.includes(name)} onChange={e=>change({confirmation_required:e.target.checked ? [...required,name] : required.filter(x=>x!==name)})}/>Всегда запрашивать подтверждение</label>}
        <label>Модель обработки результата<input list="studio-models" value={models[name]||''} placeholder="Без отдельной модели"
          onChange={e=>{const next={...models};if(e.target.value) next[name]=e.target.value;else delete next[name];change({skill_models:next});}}/></label>
      </details>}</div>)}
    <button type="button" className="studio-link" onClick={createGuide}><Plus size={15}/>Создать навык без кода</button>
    <Subagents draft={draft} agents={workspace.agents} change={change}/>
    <MCPAgentTools api={api} selected={draft.mcp_tools} onChange={mcp_tools=>change({mcp_tools})}/>
    <small>Настройки агента не отменяют обязательные подтверждения доступа.</small>
  </section>;
}

export default function AgentStudio({api, workspace, initial, history, model, guide=false, fromFile=false, onBack, onSave, refresh}) {
  const [draft,setDraft] = useState(guide ? initial || emptyGuide : {name:'', model, instructions:'', title:null, skills:[], guides:[],
    mcp_tools:[], skill_models:{}, confirmation_required:[], max_steps:10, ...initial});
  const [raw,setRaw] = useState(fromFile ? '' : null);
  const [library,setLibrary] = useState(false);
  const [creating,createGuide] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [preview,setPreview] = useState(false);
  const [dragging,setDragging] = useState(false);
  const file = useRef(null);
  const md = raw !== null;
  const isNew = !initial;
  const [versions,showVersions]=useState(false);
  const [testing,setTesting] = useState(false);
  const [running,setRunning] = useState(false);
  const [trial, setTrial] = useState(()=>({message:examples[defaultExample(draft)],max_output:512}));
  const changeTrial = patch=>setTrial(current=>({...current,...patch}));
  const [previous,setPrevious]=useState(null);
  function restore(value,number){
    setPrevious(draft);setDraft(value);setPreview(false);showVersions(false);setError('');
    setNotice('Версия '+number+' открыта в редакторе. Сохраните изменения, чтобы сделать её рабочей.');
  }
  const change = patch => setDraft(current=>({...current, ...patch}));
  const openNew = () => {setLibrary(false);createGuide(true);};
  async function attempt(action) {
    setBusy(true);setError('');setNotice('');
    try {await action();} catch(err){setError(err.message);} finally {setBusy(false);}
  }
  async function source() {
    if (md) return raw;
    const value = {...draft, name:draft.name || (guide ? 'my-skill' : 'my_agent'), instructions:draft.instructions || '# Инструкции\n'};
    if (guide && !value.description) value.description='Когда применять этот навык';
    return (await api('/markdown/export',post(value))).text;
  }
  async function read(file) {
    if (!file) return;
    if (!/\.md$/i.test(file.name) || file.size>524288) throw Error('Выберите один файл .md до 512 КиБ.');
    let text;
    try {text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}
    catch {throw Error('Не удалось прочитать файл. Сохраните его в UTF-8.');}
    setTesting(false);
    setRaw(text);
    setNotice(file.name + ' · Проверьте текст и откройте форму перед сохранением.');
  }
  async function apply() {
    const patch=await api('/markdown/preview',post({text:raw,guide}));
    if (initial) patch.name=initial.name;
    if (!guide && patch.skills) {
      patch.confirmation_required ??= draft.confirmation_required.filter(n=>patch.skills.includes(n));
      patch.skill_models ??= Object.fromEntries(Object.entries(draft.skill_models).filter(([n])=>patch.skills.includes(n)));
    }
    change(patch);setRaw(null);setPreview(false);
    setNotice('Черновик обновлён. Проверьте настройки перед сохранением.');
  }
  async function download() {
    if (!md && (!draft.name || !draft.instructions.trim() || (guide && !draft.description.trim()))) throw Error('Заполните поля формы перед выгрузкой.');
    const text=await source();
    const url=URL.createObjectURL(new Blob([text],{type:'text/markdown;charset=utf-8'}));
    const a=document.createElement('a');
    a.href=url;a.download=guide?'SKILL.md':(draft.name||'agent')+'.md';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function save() {
    if (md) return apply();
    if (!draft.instructions.trim()) throw Error('Напишите инструкции.');
    if (!guide && draft.name.startsWith('shared_')) throw Error('Префикс shared_ зарезервирован для общих агентов.');
    const fresh=isNew || draft.name!==initial.name;
    if (fresh && (guide?workspace.guides:workspace.agents).some(item=>item.name===draft.name))
      throw Error('Это имя уже занято. Выберите другое имя или откройте существующую запись.');
    const path=(guide?'/guides/':'/agents/')+encodeURIComponent(draft.name);
    const expected=!fresh&&history?'&expected='+history.current:'';
    await api(path+'?create_only='+fresh+'&markdown=true'+expected,{method:'PUT',body:JSON.stringify(draft)});
    await refresh();onSave(draft);
  }
  if (creating) return <AgentStudio key="new-guide" guide api={api} workspace={workspace} refresh={refresh} onBack={()=>createGuide(false)}
    onSave={item=>{change({guides:[...new Set([...draft.guides,item.name])]});createGuide(false);setNotice('Навык сохранён и добавлен в черновик.');}}/>;
  const Icon=guide?FileText:Bot;
  return <div className="studio" onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();setDragging(true);}}}
      onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget))setDragging(false);}}
      onDrop={e=>{e.preventDefault();setDragging(false);const files=e.dataTransfer.files;if(!busy&&!running)attempt(()=>{if(files.length!==1)throw Error('Перетащите один файл .md.');return read(files[0]);});}}>
    {dragging && <div className="studio-drop"><Upload/>Перетащите файл .md сюда</div>}
    <button type="button" className="studio-link" onClick={onBack} disabled={busy||running}><ChevronLeft size={16}/>Назад</button>
    <div className="studio-row studio-heading">
      <div className="studio-id"><span><Icon size={24}/></span><div><h1>{guide?'Навык Markdown':'Конструктор агента'}</h1>
        <small>{initial?.title || initial?.name || (guide?'Инструкция без кода':'Новый личный агент')}</small></div></div>
      <div className="studio-heading-buttons">
      {!guide && !md && <button className="button secondary" type="button" disabled={busy||running} aria-pressed={testing}
        onClick={()=>setTesting(!testing)}>{testing?<><Layers size={16}/>К навыкам</>:<><FlaskConical size={16}/>Тест агента</>}</button>}
      <button className="button primary" form="studio-form" type="submit" disabled={busy||running}>
        {md?<ArrowRight size={16}/>:<Check size={16}/>}{md?'Проверить и открыть форму':guide?'Сохранить навык':'Проверить и сохранить'}</button>
      </div>
    </div>
    {previous&&!md&&<button type="button" className="studio-link" disabled={busy||running} onClick={()=>{
      setDraft(previous);setPrevious(null);setNotice('Предыдущий черновик возвращён.');
    }}>Вернуть черновик до восстановления</button>}
    {versions&&<StudioVersions api={api} path={(guide?'/guides/':'/agents/')+initial.name}
      history={history} initial={initial} draft={draft} onClose={()=>showVersions(false)} onRestore={restore}/>}
    <form id="studio-form" onSubmit={e=>{e.preventDefault();if(!running&&!busy)attempt(save);}}>
      <fieldset disabled={busy}>
        {!testing && <div className="studio-row studio-actions">
          <Segments values={['Форма','Markdown']} value={md?'Markdown':'Форма'} onChange={tab=>{
            if ((tab==='Markdown')!==md) attempt(md?apply:async()=>setRaw(await source()));
          }}/>
          <div className="button-row">
            {history&&<button type="button" className="button secondary" disabled={md}
              title={md?'Сначала откройте форму':'Сравнить и восстановить'} onClick={()=>showVersions(true)}>
              <History size={15}/>Версии · {history.current}</button>}
            <input ref={file} type="file" hidden accept=".md" onChange={e=>{const f=e.target.files[0];e.target.value='';attempt(()=>read(f));}}/>
            <button type="button" className="button secondary" onClick={()=>file.current.click()}><Upload size={15}/>Загрузить .md</button>
            <button type="button" className="button secondary" onClick={()=>attempt(download)}><Download size={15}/>Скачать .md</button>
          </div>
        </div>}
        {error && <p role="alert" className="source-result source-error">{error}</p>}
        {notice && <p role="status" className="studio-notice">{notice}</p>}
        {md ? <section className="studio-card">
          <div className="studio-row"><h2><FileText size={18}/>{guide?'SKILL.md':'Агент в Markdown'}</h2>
            <button type="button" className="studio-link" onClick={()=>{setRaw(null);setError('');setNotice('');}}>Отменить правки</button></div>
          <textarea className="mono studio-code" aria-label="Текст Markdown" placeholder="Перетащите файл .md или напишите инструкции здесь" rows={17}
            value={raw} onChange={e=>setRaw(e.target.value)}/>
          <small>Можно вставить только текст инструкций. Параметры в шапке между строками --- заменят соответствующие поля формы. {initial && 'Имя останется прежним.'}</small>
        </section> : <div className="studio-grid">
          <fieldset disabled={running} className="studio-card studio-main">
            <h2><Settings2 size={18}/>Основное</h2>
            <div className="studio-fields">
              {!guide && <label>Отображаемое имя<input maxLength={100} value={draft.title||''} placeholder="Например, Юрист" onChange={e=>change({title:e.target.value||null})}/></label>}
              <label>{guide?'Имя навыка':'Имя агента'}<input required readOnly={guide && !!initial} pattern={guide?guideId:agentId} maxLength={64} value={draft.name}
                placeholder={guide?'review-contract':'my_assistant'} onChange={e=>change({name:e.target.value})}/>
                <small>Строчные латинские буквы, цифры и _{guide?' или -':''}</small></label>
            </div>
            {guide ? <label>Когда применять<textarea required rows={3} maxLength={1024} value={draft.description}
              placeholder="При проверке договоров поставки в интересах покупателя" onChange={e=>change({description:e.target.value})}/></label> :
              <label>Модель<input required list="studio-models" value={draft.model} placeholder="Провайдер:модель" onChange={e=>change({model:e.target.value})}/>
                <datalist id="studio-models">{workspace.models.map(m=><option key={m} value={m}/>)}</datalist></label>}
            <div className="studio-row"><strong>Инструкции</strong><button type="button" className="studio-link" aria-pressed={preview} onClick={()=>setPreview(!preview)}>{preview?'Редактировать':'Предпросмотр'}</button></div>
            {preview?<div className="studio-preview"><Markdown text={draft.instructions||'Здесь появится текст инструкции.'}/></div>:
              <textarea aria-label="Инструкции" value={draft.instructions} rows={10} required maxLength={guide?100000:undefined}
                placeholder="Опишите задачу, порядок работы и формат ответа…" onChange={e=>change({instructions:e.target.value})}/>}
            {!guide && <details><summary>Дополнительные настройки</summary>
              <label>Лимит шагов<input type="number" min="1" max="100" required value={draft.max_steps} onChange={e=>change({max_steps:Number(e.target.value)})}/></label></details>}
          </fieldset>
          {guide?<section className="studio-card"><h2><Layers size={18}/>Применение</h2>
            {[false,true].map(always=><label key={String(always)} className="studio-method">
              <input type="radio" name="activation" checked={draft['always-apply']===always} onChange={()=>change({'always-apply':always})}/>
              <span>{always?'Всегда':'По запросу модели'}<small>{always?'Добавлять инструкцию в каждый запрос.':'Модель увидит описание и сможет запросить полный текст.'}</small></span></label>)}
            <small>Подключите навык в конструкторе агента. Он содержит только текст и не выдаёт разрешений.</small>
            </section>:testing?
            <StudioTest api={api} draft={draft} workspace={workspace} trial={trial} changeTrial={changeTrial}
              running={running} setRunning={setRunning} chooseModel={model=>{
                change({model});
                setNotice('Выбрана модель '+model+'. Сохраните изменения, чтобы применить её к агенту.');
              }} close={()=>setTesting(false)}/>:
            <Attachments api={api} workspace={workspace} draft={draft} change={change} openLibrary={()=>setLibrary(true)} createGuide={openNew}/>}
        </div>}
      </fieldset>
    </form>
    {library && <Library workspace={workspace} draft={draft} change={change} onClose={()=>setLibrary(false)} onNew={openNew}/>}
  </div>;
}
