import React, {useEffect, useMemo, useRef, useState} from 'react';
import {ArrowRightLeft, ChevronRight, Download, FileDiff, FileText, History, Search, X} from 'lucide-react';
import {artifactUrl} from './chat-artifacts';
import {filterDocuments, versionDetails, versionPair, downloadWord} from './file-versions';
import DocumentDiff from './DocumentDiff';

const shortDate = new Intl.DateTimeFormat('ru-RU',{day:'numeric', month:'short',hour:'2-digit',minute:'2-digit'});

export function VersionHistory({versions, current, onOpen, onCompare, error}) {
  if (error) return <p className="version-state" role="alert">{error}</p>;
  if (!versions) return <p className="version-state" role="status">Загружаю версии…</p>;
  const numbered = new Map(versions.map((item,i)=>[item.id,versions.length-i]));
  const active = versions.find(item=>item.id===current.id);
  return <section className="version-history" aria-label="История версий">
    <p>{versions.length===1 ? 'Пока одна версия. Сохраните правку в Word или сравните с отдельным файлом.'
      : 'Здесь собраны исходный документ и связанные с ним копии.'}</p>
    {versions.map((file,i)=>{
      const selected=file.id===current.id;
      const parent=numbered.get(file.original);
      const n=versions.length-i;
      return <div key={file.id} className="version-entry" aria-current={selected||undefined}>
        <button type="button" className="version-open" onClick={()=>onOpen(file)} aria-label={'Открыть версию '+n+' · '+file.name}>
          <span className="version-num">{n}</span>
          <span>
            <small>{selected && <b>Открыта · </b>}{file.manual?'Ваша правка':parent?'Копия':'Документ'}
              {parent && ' на основе № '+parent}</small>
            <strong title={file.name}>{file.name}</strong>
            <small>{versionDetails(file)}</small>
          </span>
        </button>
        {!selected&&active&&<button type="button" title="Сравнить с открытой версией"
          aria-label={'Сравнить с версией '+n} onClick={()=>onCompare(versionPair(active,file))}><FileDiff size={17}/></button>}
        <a href={artifactUrl(file)} download={file.name} title="Скачать" aria-label={'Скачать версию '+n}><Download size={16}/></a>
      </div>;
    })}
  </section>;
}

function FileChooser({api, other, versions, onSelect, onCancel}) {
  const [files,setFiles]=useState(null), [error,setError]=useState('');
  const [query,setQuery]=useState(''), [limit,setLimit]=useState(40);
  useEffect(()=>{
    const controller=new AbortController();
    api('/file-library/documents',{signal:controller.signal,cache:'no-store'})
      .then(data=>{if(!controller.signal.aborted)setFiles(data.files);})
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[api]);
  const related=useMemo(()=>new Set(versions?.map(v=>v.id)),[versions]);
  const items=filterDocuments(files||[],other?.id,query,related);
  return <div className="compare-picker">
    <div className="compare-search">
      <label><Search size={16}/><input autoFocus={window.matchMedia('(pointer: fine)').matches} type="search"  value={query} aria-label="Найти документ для сравнения"
        placeholder="Найти в «Моих файлах»" onChange={e=>{setQuery(e.target.value);setLimit(40);}}/></label>
      {onCancel&&<button type="button" aria-label="Отменить выбор файла" onClick={onCancel}><X size={17}/></button>}
    </div>
    <div className="compare-choices">
      {error?<p role="alert">{error}</p>:!files?<p role="status">Открываю библиотеку…</p>:!items.length?
        <p role="status">{query?'Ничего не найдено. Измените запрос.':'Загрузите второй документ в «Мои файлы».'}</p>:
        items.slice(0,limit).map(file=><button type="button" key={file.id} className="version-open"
          onClick={()=>onSelect(file)}>
          {related.has(file.id)?<History size={17}/>:<FileText size={17}/>}
          <span><strong title={file.name}>{file.name}</strong>
            <small>{related.has(file.id)&&'Версия · '}{versionDetails(file)}</small></span>
          <ChevronRight size={14}/>
        </button>)}
      {items.length>limit&&<button type="button" onClick={()=>setLimit(n=>n+40)}>Показать ещё · {items.length-limit}</button>}
    </div>
  </div>;
}

function Differences({api, before, after}) {
  const [data,setData]=useState(null), [error,setError]=useState(''), [problem,setProblem]=useState('');
  const [saving,setSaving]=useState(false);
  const download=useRef(null);
  const path='/files/'+before.id+'/compare';
  useEffect(()=>{
    const controller=new AbortController();
    api(path,{method:'POST',body:JSON.stringify({other_id:after.id}),signal:controller.signal,cache:'no-store'})
      .then(result=>{if(!controller.signal.aborted)setData(result);})
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>{controller.abort();download.current?.abort();};
  },[api,path,after.id]);
  async function exportComparison() {
    download.current=new AbortController();
    setSaving(true);setProblem('');
    try {
      await downloadWord(path+'/word',{other_id:after.id},before.name.replace(/\.docx$/i,'')+' — сравнение.docx',download.current.signal);
    } catch(e) {if(e.name!=='AbortError')setProblem(e.message);}
    finally {setSaving(false);}
  }
  if(error) return <p role="alert" className="version-state">{error}</p>;
  if(!data) return <p role="status" className="version-state">Сравниваю текст документов…</p>;
  const canExport = !data.tracked && before.extension==='docx' && after.extension==='docx' && Object.values(data.counts).some(Boolean);
  return <>
    <DocumentDiff data={data}/>
    {canExport&&<div className="compare-export">
      {problem?<span role="alert">{problem}</span>:<small>Для двух DOCX без непринятых правок</small>}
      <button type="button" disabled={saving} onClick={exportComparison}>
        <Download size={15}/>{saving?'Готовлю…':'Скачать с правками Word'}
      </button>
    </div>}
  </>;
}

export function CompareFiles({api, pair, versions, onChange}) {
  const [picking,setPicking]=useState(!pair[0]?0:!pair[1]?1:null);
  const [before,after]=pair;
  const focused=useRef(null);
  function choose(file) {
    const next=[...pair];next[picking]=file;
    onChange(next);
    setPicking(!next[0]?0:!next[1]?1:null);
    focused.current?.focus();
  }
  return <>
    <div className="compare-pair">
      {['Было','Стало'].map((label,i)=>{
        const file=pair[i];
        return <React.Fragment key={label}>
          {i===1&&<button type="button" className="compare-swap" disabled={!before||!after}
            aria-label="Поменять документы местами" title="Поменять местами"
            onClick={()=>{onChange([after,before]);setPicking(null);}}><ArrowRightLeft size={16}/></button>}
          <button type="button" aria-label={'Выбрать документ «'+label+'»'} title={file ? file.name+' · '+versionDetails(file) : 'Выберите документ'}
            className="compare-side" aria-pressed={picking===i} ref={picking===i?focused:null}
            onClick={()=>setPicking(i)}>
            <small>{label}{file?.created?' · '+shortDate.format(file.created*1000):''}</small><strong>{file?.name||'Выбрать файл'}</strong>
          </button>
        </React.Fragment>;
      })}
    </div>
    {picking!=null ? <FileChooser key={picking} api={api} other={pair[1-picking]} versions={versions}
      onSelect={choose} onCancel={before&&after?()=>setPicking(null):null}/> :
      <Differences key={before.id+after.id} before={before} after={after} api={api}/>}
  </>;
}
