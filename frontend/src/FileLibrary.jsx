import React, {useEffect, useRef, useState} from 'react';
import {ArchiveRestore, ArrowUpRight, Check, ChevronDown, Download, FileDiff, FileImage, Files, FileSpreadsheet,
  FileText, FolderOpen, Info, MessageSquarePlus, Presentation, Search, Trash2, Upload, X} from 'lucide-react';
import ResultPanel from './ResultPanel';
import {CompareFiles} from './FileVersions';
import {PRIVATE_FILE_HINT, WORKSPACE_FILE_ACCEPT, fileFormat, imagePreviewUrl, isImageFile, libraryIndex, uploadOfficeFile} from './officeUpload';
import {privateCompatible} from './chat-documents';

const groups = [
  ['word','Документы',FileText,'doc docx dot dotx odt ott fodt rtf txt'],
  ['md','Markdown',FileText,'md markdown'],
  ['pdf','PDF',FileText,'pdf'],
  ['sheet','Таблицы',FileSpreadsheet,'xls xlsx xlsb xlt xltx ods ots fods csv tsv'],
  ['slides','Презентации',Presentation,'ppt pptx pps ppsx pot potx odp otp fodp'],
  ['image','Изображения',FileImage,'heic heif jpeg jpg png webp'],
];
const group = file=>groups.find(row=>row[3].split(' ').includes(file.extension))||groups[0];
const date = new Intl.DateTimeFormat('ru-RU',{day:'numeric', month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});
const size = n=>n<1024?n+' Б':n<1048576?Math.ceil(n/1024)+' КБ':(n/1048576).toFixed(1)+' МБ';
const url = file=>file.generated?'/api/images/'+file.id:'/api/files/'+file.id+'/download';
const attachment = file=>({id:file.id,name:file.name,extension:file.extension,size:file.size,sha256:file.sha256,generated:file.generated,url:url(file)});
const stateLabels = {running:'В работе',queued:'В очереди',waiting:'Ждёт согласования',done:'Завершён',error:'Ошибка',
  partial:'Частично готов',interrupted:'Прерван',cancelled:'Остановлен'};

function Modal({title,close,children,variant=''}) {
  const ref = useRef(null);
  useEffect(()=>{
    const dialog=ref.current;
    dialog.showModal();
    dialog.querySelector('input[type=search]')?.focus();
    return ()=>dialog.close();
  },[]);
  return <dialog ref={ref} aria-label={title} className={'vault-dialog '+variant}
    onCancel={e=>{e.preventDefault();close();}}>{children}</dialog>;
}

function author(file,display) {
  return file.result && !file.manual ? display(file.author) : file.author;
}

function Details({file,original,onOpen,display}) {
  return <div className="vault-details">
    <strong>{file.name}</strong>
    <p>{file.result?'Создал':'Добавил'} · {author(file,display)} · {date.format(file.created*1000)}</p>
    {!!file.projects.length&&<p>Проекты · {file.projects.map(p=>p.title).join(', ')}</p>}
    {!!file.folders.length&&<p>Умные папки · {file.folders.join(', ')}</p>}
    {original&&<p>Исходник · {!file.trashed&&!original.trashed?<a href={url(original)} download={original.name}>{original.name}</a>:original.name}</p>}
    {!!file.dialogs.length&&<div><h3>Диалоги</h3>{file.dialogs.map(d=><button type="button" className="vault-link"
      key={d.scope+d.agent+d.id} onClick={()=>onOpen(d)}>{d.title}{d.archived_at?' · В архиве':''}<ArrowUpRight size={14}/></button>)}</div>}
    {!!file.runs.length&&<div><h3>Запуски</h3>{file.runs.map(run=><div key={run.id} className="vault-run">
      <span>{run.title||display(run.agent)}</span><small>{stateLabels[run.status]||run.status} · {date.format(new Date(run.started))}</small>
    </div>)}</div>}
  </div>;
}

function Catalog({api,display,onOpen,onAttach,onClose,picker,privateMode,notify,initialProject}) {
  const [rows,setRows]=useState(null), [error,setError]=useState(''), [pending,setPending]=useState('');
  const [tab,setTab]=useState('all'), [query,setQuery]=useState(''), [kind,setKind]=useState(''), [project,setProject]=useState(initialProject?.id||'');
  const [expanded,setExpanded]=useState(''), [preview,setPreview]=useState(null), [move,setMove]=useState(null);
  const [chosen,setChosen]=useState([]), [limit,setLimit]=useState(30);
  const [comparison,setComparison]=useState(null);
  const uploadRef=useRef(null),editorGuard=useRef(null);
  async function reload() {
    setRows(await api('/file-library',{cache:'no-store'}));
  }
  useEffect(()=>{reload().catch(e=>setError(e.message));},[]);
  const list=privateMode?(rows||[]).filter(privateCompatible):rows||[], trash=tab==='trash';
  const live=list.filter(f=>!f.trashed);
  const tabs=[['all','Все',live.length],['input','Исходники',live.filter(f=>!f.result).length],
    ['result','Результаты',live.filter(f=>f.result).length]];
  if(!picker)tabs.push(['trash','Корзина',list.length-live.length]);
  const projects=new Map();
  if(initialProject)projects.set(initialProject.id,initialProject.title);
  for(const file of list)for(const p of file.projects)projects.set(p.id,p.title);
  const terms=query.trim().toLowerCase().split(/\s+/);
  const visible=list.filter(f=>{
    if(!!f.trashed!==trash||(tab==='input'&&f.result)||(tab==='result'&&!f.result))return false;
    if(kind&&kind!==(privateMode?fileFormat(f):group(f)[0])||project&&!f.projects.some(p=>p.id===project))return false;
    const search=[f.name,f.author,author(f,display)||'',...f.folders,...f.projects.map(p=>p.title),
      ...f.dialogs.map(d=>d.title),...f.runs.map(r=>r.title)].join(' ').toLowerCase();
    return terms.every(t=>search.includes(t));
  });
  const reset=()=>{setQuery('');setKind('');setProject('');setLimit(30);};
  function attach(files) {
    try {onAttach(files.map(attachment));}
    catch(e){setError(e.message);}
  }
  async function upload(e) {
    const files=Array.from(e.target.files);
    e.target.value='';
    if(!files.length)return;
    const errors=[];
    setPending('Сверяю с библиотекой…');
    setError('');
    let reused=0;
    try {
      const index=await libraryIndex();
      for(const [i,file] of files.entries()){
        setPending('Загрузка · '+(i+1)+' из '+files.length);
        try {if((await uploadOfficeFile(file,undefined,index)).reused)reused++;}
        catch(e){errors.push(file.name+' — '+e.message);}
      }
      if(reused)notify('Уже в библиотеке · '+reused+' · Копии не создавались');
    }catch(e){errors.push(e.message);}
    reset();setTab('all');
    try {await reload();}catch(e){errors.push(e.message);}
    setPending('');setError(errors.join(' '));
  }
  async function change() {
    const file=move;
    setError('');setPending(trash?'Восстанавливаю…':'Перемещаю…');
    try {
      await api('/file-library/'+file.id,{method:'PUT',body:JSON.stringify({trashed:!file.trashed})});
      setMove(null);setExpanded('');
      await reload();
      notify(file.trashed?'Файл восстановлен':'Файл в корзине');
    }catch(e){setMove(null);setError(e.message);}
    finally{setPending('');}
  }
  function attachPreview(file) {
    return <footer className="version-attach">
      {isImageFile(file)&&<a className="vault-action" href={url(file)} download={file.name}><Download size={16}/>Скачать</a>}
      <button type="button" className="button primary" onClick={()=>{
        if(!picker) return attach([file]);
        if(!chosen.some(f=>f.id===file.id)) setChosen([...chosen,list.find(f=>f.id===file.id)||file]);
        setPreview(null);
      }}><MessageSquarePlus size={16}/>{picker?'Выбрать файл':'В новый диалог'}</button>
    </footer>;
  }
  return <section className={'studio vault'+(picker?' vault-picker':'')}>
    <div className="studio-row studio-heading">
      <div className="studio-id"><span><Files size={24}/></span><div><h1>{picker?'Из библиотеки':'Мои файлы'}</h1>
        <small>{privateMode?'Для приватного запроса · '+PRIVATE_FILE_HINT:picker?'Выберите документы и фотографии для запроса':'Загрузки и результаты работы агентов'}</small></div></div>
      {picker?<button className="vault-action" type="button" onClick={onClose} aria-label="Закрыть библиотеку"><X size={20}/></button>:
        <div className="vault-controls">
          <button type="button" className="button secondary vault-compare" aria-label="Сравнить документы" title="Сравнить документы"
            onClick={()=>setComparison([null,null])} disabled={!!pending||!rows}><FileDiff size={17}/><span>Сравнить</span></button>
          <input type="file" ref={uploadRef} hidden accept={WORKSPACE_FILE_ACCEPT} multiple onChange={upload}/>
          <button type="button" className="button primary vault-upload" disabled={!!pending||!rows} onClick={()=>uploadRef.current.click()}>
            <Upload size={16}/>Загрузить</button></div>}
    </div>
    <div className="vault-tabs" role="group" aria-label="Разделы библиотеки">{tabs.map(([key,label,count])=>
      <button key={key} type="button" aria-pressed={tab===key} aria-label={label} onClick={()=>{setTab(key);setExpanded('');setLimit(30);}}>
        {key==='trash'&&<Trash2 size={15}/>}{label}<span>{count}</span></button>)}</div>
    <div className="vault-filters">
      <label><Search size={17}/><input aria-label="Поиск файлов" type="search" placeholder="Название, проект, агент или диалог"
        value={query} onChange={e=>{setQuery(e.target.value);setLimit(30);}}/></label>
      <select aria-label="Формат" value={kind} onChange={e=>setKind(e.target.value)}>
        <option value="">Все форматы</option>{(privateMode?[['docx','DOCX'],['md','Markdown'],['txt','TXT']]:groups).map(([id,text])=><option key={id} value={id}>{text}</option>)}</select>
      {!!projects.size&&<select aria-label="Проект" value={project} onChange={e=>setProject(e.target.value)}>
        <option value="">Все проекты</option>{Array.from(projects,([id,title])=><option key={id} value={id}>{title}</option>)}</select>}
    </div>
    {error&&<p role="alert">{error}</p>}
    {project&&!picker&&<p className="vault-note">Фильтр проекта применяется к списку. Чтобы добавить документ в проект, загрузите его в связанную умную папку.</p>}
    {trash&&<p className="vault-note">Файлы в корзине занимают место. Скачивание и просмотр станут доступны после восстановления.</p>}
    {pending&&<p role="status">{pending}</p>}
    <div className="vault-list">
      {!rows&&!error?<p role="status">Загружаю библиотеку…</p>:!visible.length?<div className="vault-empty">
        <FolderOpen size={34}/><h2>{query||kind||project?'Ничего не найдено':trash?'Корзина пуста':privateMode?'Нет файлов для приватного запроса':'Здесь пока нет файлов'}</h2>
        {(query||kind||project)?<button type="button" onClick={reset}>Сбросить фильтры</button>:!trash&&<small>Загрузите файл или создайте документ с агентом.</small>}
      </div>:visible.slice(0,limit).map(file=>{
        const [type,,Icon]=group(file), open=expanded===file.id, selected=chosen.includes(file);
        const title=file.name;
        const toggle=()=>setExpanded(open?'':file.id);
        const choose=()=>setChosen(current=>selected?current.filter(f=>f!==file):[...current,file]);
        return <article key={file.id} className={selected?'selected':''}>
          <div className="vault-row">
            <button type="button" className="vault-title" aria-label={(picker?'Выбрать ':trash?'Сведения о файле ':'Просмотр ')+title}
              aria-pressed={picker?selected:undefined} onClick={picker?choose:trash?toggle:()=>setPreview(file)}>
              <span className={'vault-icon '+type}>{selected?<Check size={19}/>:<Icon size={20}/>}</span>
              <span><strong title={title}>{title}</strong><small>{file.extension.toUpperCase()} · {size(file.size)}
                {file.projects.length?' · '+file.projects[0].title:file.folders.length?' · '+file.folders[0]:''}</small></span>
            </button>
            <div className="vault-meta"><span>{author(file,display)}</span>
              <small>{date.format((file.trashed||file.created)*1000)}</small></div>
            <div className="vault-actions">
              {picker?<button type="button" className="vault-action" aria-label={'Просмотр '+title} title="Просмотр" onClick={()=>setPreview(file)}><Search size={16}/></button>:
                <>
                  {!trash&&<a href={url(file)} download={title} aria-label={'Скачать '+title} className="vault-action" title="Скачать"><Download size={17}/></a>}
                  <button type="button" aria-label={'Сведения · '+title} title="Диалоги, проекты и запуски" className="vault-action" aria-expanded={open} onClick={toggle}>
                    {open?<ChevronDown size={17}/>:<Info size={17}/>}</button>
                  <button type="button" className="vault-action" disabled={!!pending} title={trash?'Восстановить':'В корзину'}
                    aria-label={(trash?'Восстановить ':'В корзину ')+title} onClick={()=>setMove(file)}>
                    {trash?<ArchiveRestore size={17}/>:<Trash2 size={16}/>}</button>
                </>}
            </div>
          </div>
          {open&&<Details {...{file,onOpen,display}} original={list.find(f=>f.id===file.original)}/>}
        </article>;
      })}
      {visible.length>limit&&<button type="button" className="vault-more" onClick={()=>setLimit(n=>n+30)}>Показать ещё · {visible.length-limit}</button>}
    </div>
    {picker&&<footer><small>Выбрано · {chosen.length}</small>
      <button type="button" className="button primary" disabled={!chosen.length} onClick={()=>attach(chosen)}>Прикрепить</button></footer>}
    {comparison&&<Modal title="Сравнить документы" variant="vault-preview" close={()=>setComparison(null)}>
      <section className="result-panel">
        <header><FileDiff size={18}/><strong>Сравнить документы</strong>
          <button aria-label="Закрыть сравнение" onClick={()=>setComparison(null)}><X size={18}/></button>
        </header>
        <CompareFiles api={api} pair={comparison} onChange={setComparison}/>
      </section>
    </Modal>}
    {preview&&<Modal title={preview.name} variant="vault-preview" close={()=>{if(!editorGuard.current||editorGuard.current())setPreview(null);}}>
      {isImageFile(preview)?<><div className="vault-photo">
        <header><strong>{preview.name}</strong><button type="button" className="vault-action" aria-label="Закрыть просмотр" onClick={()=>setPreview(null)}><X size={19}/></button></header>
        <img src={imagePreviewUrl(preview)} alt={preview.name}/></div>{attachPreview(preview)}</>:
        <ResultPanel api={api} editorGuard={editorGuard} result={{file:preview}} onClose={()=>setPreview(null)} readOnly={picker}
          attachAction={attachPreview} onSaved={file=>{
            setPreview(file);
            reload().catch(e=>setError(e.message));
          }}/>}
    </Modal>}
    {move&&<Modal title={trash?'Восстановление':'Перенос в корзину'} variant="vault-confirm" close={()=>{if(!pending)setMove(null);}}>
      <h2>{trash?'Восстановить файл?':'Переместить в корзину?'}</h2>
      <p>{move.name}</p>
      <p>{trash?'Прежние ссылки и поиск по базам знаний снова заработают.':'Ссылки перестанут работать. Файл исчезнет из поиска по базам знаний. История диалогов сохранится.'}</p>
      {!!move.folders.length&&<p>{trash?'Файл вернётся в папки с их текущими настройками индексации.':'Файл будет убран из умных папок и их индексов.'} {move.folders.join(', ')}</p>}
      <footer><button type="button" className="button secondary" onClick={()=>setMove(null)} disabled={!!pending}>Отмена</button>
        <button type="button" className="button primary" onClick={change} disabled={!!pending}>{trash?'Восстановить':'В корзину'}</button></footer>
    </Modal>}
  </section>;
}

export default function FileLibrary(props) {
  return props.picker?<Modal title="Выбор файлов" variant="vault-choose" close={props.onClose}><Catalog {...props}/></Modal>:<Catalog {...props}/>;
}
