import React,{useEffect,useRef,useState} from 'react';
import {Plus,BookOpen,Upload,FileText,Trash2} from 'lucide-react';
import KnowledgeGraph from './KnowledgeGraph';
import Progress from './Progress';
import {OFFICE_FILE_ACCEPT, OFFICE_FILE_LIMIT_MIB, uploadOfficeFile} from './officeUpload';

export default function Knowledge({api,notify,reportError,onConnect}){
 const [collections,setCollections]=useState([]),[selected,setSelected]=useState('default'),[documents,setDocuments]=useState([]),[settings,setSettings]=useState(null);
 const [create,setCreate]=useState(false),[name,setName]=useState(''),[description,setDescription]=useState(''),[adding,setAdding]=useState(false),[mode,setMode]=useState('file'),[file,setFile]=useState(null),[title,setTitle]=useState(''),[text,setText]=useState(''),[consent,setConsent]=useState(false),[busy,setBusy]=useState(false);
 const [showGraph, setShowGraph] = useState(false);
 const picker=useRef(null),documentLoad=useRef(0),uploadedDocument=useRef(null);
 async function load(){const rows=await api('/knowledge/collections');setCollections(rows);return rows}
 async function loadDocuments(id){const revision=++documentLoad.current;const value=await api('/knowledge/collections/'+id);if(documentLoad.current===revision)setDocuments(value.documents)}
 useEffect(()=>{load().catch(reportError);api('/settings').then(setSettings).catch(reportError)},[]);
 useEffect(()=>{if(selected)loadDocuments(selected).catch(reportError)},[selected]);
 const current=collections.find(c=>c.id===selected);
 const embedding=settings?.embeddings;
 async function createCollection(e){e.preventDefault();setBusy(true);try{const row=await api('/knowledge/collections',{method:'POST',body:JSON.stringify({name,description})});await load();setSelected(row.id);setCreate(false);setName('');setDescription('');notify('Личная база знаний создана')}catch(e){reportError(e)}finally{setBusy(false)}}
 async function saveEmbedding(e){e.preventDefault();setBusy(true);try{const value=await api('/knowledge/config',{method:'PUT',body:JSON.stringify(embedding)});setSettings(s=>({...s,embeddings:value}));notify('Embedding-модель сохранена')}catch(e){reportError(e)}finally{setBusy(false)}}
 function changeEmbedding(key,value){setConsent(false);setSettings(s=>({...s,embeddings:{...s.embeddings,[key]:value}}))}
 function startAdding(){uploadedDocument.current=null;setAdding(true);setConsent(false);setFile(null);setTitle('');setText('')}
 async function add(e){
  e.preventDefault();if(!consent)return;setBusy(true);
  try{
   if(mode==='text')await api('/knowledge/collections/'+selected+'/note',{method:'POST',body:JSON.stringify({title,text,approved:true})});
   else{
    if(uploadedDocument.current?.file!==file){
     const uploaded=await uploadOfficeFile(file);
     uploadedDocument.current={file,id:uploaded.id};
    }
    await api('/knowledge/collections/'+selected+'/index',{method:'POST',body:JSON.stringify({file_id:uploadedDocument.current.id,approved:true})});
   }
   uploadedDocument.current=null;setAdding(false);setFile(null);setText('');setConsent(false);await load();await loadDocuments(selected);notify('Знания добавлены в выбранную базу');
  }catch(e){reportError(e)}finally{setBusy(false)}
 }
 async function remove(){if(!window.confirm('Удалить эту базу и её векторы? Исходные документы останутся в личных файлах.'))return;setBusy(true);try{await api('/knowledge/collections/'+selected,{method:'DELETE',body:JSON.stringify({approved:true})});setSelected('default');await load();notify('База удалена')}catch(e){reportError(e)}finally{setBusy(false)}}
 return <div className="workspace-page knowledge-page">
  <div className="page-heading"><div><h1>Знания</h1><p>Личные базы документов. Подключайте нужные базы отдельно в каждом диалоге.</p></div><div className="button-row">{!showGraph && <button className="button secondary" disabled={busy} onClick={()=>setCreate(!create)}><Plus size={16}/>Новая база</button>}{!showGraph && <button className="button primary" disabled={busy||!selected} onClick={startAdding}><Upload size={16}/>Добавить знания</button>}</div></div>
  <nav className="settings-tabs" aria-label="Представление знаний"><button aria-pressed={!showGraph} className={!showGraph ? 'active' : ''} disabled={busy} onClick={()=>setShowGraph(false)}>Базы знаний</button><button aria-pressed={showGraph} className={showGraph ? 'active' : ''} disabled={busy} onClick={()=>setShowGraph(true)}>Граф знаний</button></nav>
  {showGraph ? <KnowledgeGraph api={api} collections={collections} initialCollection={selected} reportError={reportError} onOpenCollection={id=>{setSelected(id);setAdding(false);setShowGraph(false)}}/> : <>
  {create&&<form className="panel" onSubmit={createCollection}><h2>Новая личная база знаний</h2><label>Название<input autoFocus required maxLength={100} value={name} onChange={e=>setName(e.target.value)} placeholder="Например, Договоры или Документы проекта"/></label><label>Описание<input maxLength={500} value={description} onChange={e=>setDescription(e.target.value)}/></label><div className="button-row"><button className="button primary" disabled={busy}>Создать базу</button><button type="button" className="button secondary" onClick={()=>setCreate(false)}>Отмена</button></div></form>}
  <div className="knowledge-layout"><aside className="knowledge-collections">{collections.map(c=><button className={'panel knowledge-card '+(c.id===selected?'selected':'')} key={c.id} disabled={busy} onClick={()=>{setSelected(c.id);setAdding(false)}}><BookOpen size={20}/><strong>{c.name}</strong><small>{c.documents} документов · {c.chunks} фрагментов</small>{c.description&&<p>{c.description}</p>}</button>)}</aside>
  <section className="panel"><div className="panel-heading"><BookOpen size={19}/><h2>{current?.name||'Выберите базу'}</h2></div><p className="muted">Векторы и документы доступны только вам. Один документ можно добавить в несколько ваших баз.</p><div className="button-row"><button className="button secondary" disabled={busy||!current} onClick={()=>onConnect([selected])}>Подключить эту базу к диалогу</button>{selected!=='default'&&<button className="button secondary" disabled={busy} onClick={remove}><Trash2 size={15}/>Удалить базу</button>}</div>
   {settings&&<details className="embedding-settings" open={!embedding.enabled}><summary>Embedding-модель · {embedding.enabled?embedding.model:'не включена'}</summary><form onSubmit={saveEmbedding}><p className="muted">Выбранный провайдер получает текст для индексации и запросы поиска. Внешний API может тарифицироваться.</p><label className="checkbox-label"><input type="checkbox" checked={embedding.enabled} onChange={e=>changeEmbedding('enabled',e.target.checked)}/>Включить индексацию и поиск</label><label>Провайдер<select value={embedding.provider} onChange={e=>changeEmbedding('provider',e.target.value)}>{Object.entries(settings.providers).filter(([,value])=>value.type==='openai').map(([p])=><option key={p}>{p}</option>)}</select></label><label>Embedding-модель<input value={embedding.model} required onChange={e=>changeEmbedding('model',e.target.value)} placeholder="text-embedding-3-small"/></label><label>Размерность (0 — стандартная)<input type="number" min={0} max={8192} value={embedding.dimensions} onChange={e=>changeEmbedding('dimensions',Number(e.target.value))}/></label><button className="button secondary" disabled={busy}>Сохранить embedding-модель</button></form></details>}
   {adding&&<form className="knowledge-add" onSubmit={add}><h3>Добавить знания в «{current?.name}»</h3><div className="button-row"><button type="button" className={'button '+(mode==='file'?'primary':'secondary')} disabled={busy} onClick={()=>{setMode('file');setConsent(false)}}>Документ</button><button type="button" className={'button '+(mode==='text'?'primary':'secondary')} disabled={busy} onClick={()=>{setMode('text');setConsent(false)}}>Текст</button></div>{mode==='file'?<label>Документ Office, PDF, TXT или Markdown · до {OFFICE_FILE_LIMIT_MIB} МиБ<input ref={picker} type="file" accept={OFFICE_FILE_ACCEPT} required onChange={e=>{setFile(e.target.files?.[0]||null);setConsent(false)}}/></label>:<><label>Заголовок заметки<input required maxLength={100} value={title} onChange={e=>{setTitle(e.target.value);setConsent(false)}}/></label><label>Знания<textarea required maxLength={50000} rows={8} value={text} onChange={e=>{setText(e.target.value);setConsent(false)}}/></label></>}
    {busy && <Progress label="Добавление в базу знаний"/>}<label className="checkbox-label"><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/>Подтверждаю передачу текста провайдеру {embedding?.provider}, модель {embedding?.model}, и возможную оплату API.</label><div className="button-row"><button className="button primary" disabled={busy||!consent||!embedding?.enabled}>{busy?'Добавление…':'Добавить и индексировать'}</button><button type="button" className="button secondary" disabled={busy} onClick={()=>setAdding(false)}>Отмена</button></div>{!embedding?.enabled&&<p className="muted">Сначала включите и сохраните embedding-модель выше.</p>}</form>}
   <div className="knowledge-documents"><h3>Документы базы</h3>{documents.length?documents.map(d=><div className="knowledge-document" key={d.file_id}><FileText size={17}/><a href={'/api/files/'+d.file_id+'/download'}>{d.name}</a><span>{d.chunks} фрагментов</span><button type="button" className="button secondary" disabled={busy} onClick={async()=>{if(!window.confirm('Убрать документ из этой базы? Исходный файл сохранится.'))return;setBusy(true);try{await api('/knowledge/collections/'+selected+'/documents/'+d.file_id,{method:'DELETE',body:JSON.stringify({approved:true})});await loadDocuments(selected);await load()}catch(e){reportError(e)}finally{setBusy(false)}}}>Убрать из базы</button></div>):<p className="muted">Пока пусто. Нажмите «Добавить знания», чтобы загрузить документ или написать заметку.</p>}</div>
  </section></div></>}
 </div>
}
