import React, {useEffect, useRef, useState} from 'react';
import {ArrowLeft, ArrowRight, Check, Download, FileUp, Highlighter, History, Play, RotateCcw, ShieldCheck, X} from 'lucide-react';
import {PRIVATE_FILE_ACCEPT} from './officeUpload';
import {documentText} from './private-chat';
import {useNerVault} from './NerVault';
import {annotate, fineTune, labels, mark, readExamples, splitText, unpack, unsupportedCount} from './ner-model';
import holdout from '../../tools/privacy-ner/holdout.jsonl';

const reference=readExamples(holdout);
const url='/model-center/ner';
const types=Object.entries(labels);
const example='Менеджер Антон Соколов согласовал запуск проекта «Полярная звезда». Партнёр ЛайтВектор передал акт № ЛВ-912. Встречу организовала Лидия Громова.';
const version=n=>n?'v'+n:'Встроенная';

function Annotation({row, change, next, busy}) {
  const box=useRef(null);
  const [range,setRange]=useState(null);
  const [error,setError]=useState('');
  function readRange(){
    const selection=window.getSelection();
    if(!selection?.rangeCount||selection.isCollapsed){setRange(null);return;}
    const r=selection.getRangeAt(0);
    if(!box.current.contains(r.commonAncestorContainer)) return;
    const prefix=r.cloneRange();
    prefix.selectNodeContents(box.current);
    prefix.setEnd(r.startContainer,r.startOffset);
    const start=prefix.toString().length;
    setRange([start,start+r.toString().length]);
    setError('');
  }
  function apply(entities) {
    setRange(null);setError('');
    change({...row,entities,reviewed:false});
  }
  function add(kind) {
    try{apply(mark(row.text,row.entities,...range,kind));window.getSelection()?.removeAllRanges();}
    catch(e){setError(e.message);}
  }
  const spans=[];
  let pos=0;
  row.entities.forEach(({start,value,kind})=>{
    spans.push(row.text.slice(pos,start),<mark title={labels[kind]} data-kind={kind} key={start}>{value}</mark>);
    pos=start+value.length;
  });
  const unsupported=unsupportedCount(row);
  return <>
    <p className="mc-muted">Выделите фразу в тексте и выберите категорию. Проверьте каждую подсказку и отметьте пропуски.</p>
    <div className="ner-text" ref={box} onMouseUp={readRange} onKeyUp={readRange} onTouchEnd={readRange}
      tabIndex={0} spellCheck={false} aria-label="Текст для разметки">{spans}{row.text.slice(pos)}</div>
    <div className="ner-line ner-types">{types.map(([kind,name])=>
      <button key={kind} type="button" disabled={busy||!range} data-kind={kind} onClick={()=>add(kind)}>{name}</button>)}</div>
    {error && <p role="alert">{error}</p>}
    <div className="ner-tags">
      {row.entities.map(({start,kind,value},i)=><div key={start}>
        <span data-kind={kind}>{value}</span>
        <select value={kind} disabled={busy} aria-label={'Категория метки '+(i+1)}
          onChange={e=>apply(row.entities.map((entry,j)=>i===j?{...entry,kind:e.target.value}:entry))}>
          {types.map(([key,title])=><option key={key} value={key}>{title}</option>)}
        </select>
        <button type="button" className="icon-button" disabled={busy} aria-label={'Снять метку '+(i+1)}
          onClick={()=>apply(row.entities.filter((_,j)=>i!==j))}><X size={16}/></button>
      </div>)}
      {!row.entities.length && <small>Меток нет. Если данные отсутствуют, подтвердите фрагмент как отрицательный пример.</small>}
    </div>
    {!!unsupported && <p className="mc-caution">Не совпадают границы у {unsupported} меток. Модель не сможет выучить их напрямую. Уточните выделение или сохраните для дальнейшей разметки.</p>}
    <div className="ner-line">
      <button type="button" className="button secondary" disabled={busy}
        onClick={()=>{change({...row,reviewed:!row.reviewed});if(!row.reviewed)next();}}>
        <Check size={16}/>{row.reviewed?'Вернуть на проверку':'Подтвердить разметку'}
      </button>
      {row.reviewed && <strong className="mc-trust">Проверено</strong>}
    </div>
  </>;
}

function Scores({label,score}){
  return <div><small>{label}</small><strong>{score.hits} из {score.expected}</strong>
    <span>Пропущено {score.expected-score.hits} · лишних {score.extra}</span></div>;
}

function Comparison({result,busy,publish}) {
  const {before,after,blocked,control}=result;
  return <section className="mc-card ner-card">
    <h2>Проверка новой версии</h2>
    <p>{reference.length} контрольных примера и {control} ваших проверочных фрагментов. Совпасть должны и категория, и границы.</p>
    <div className="ner-scores"><Scores label="Действующая" score={before}/><Scores label="После обучения" score={after}/></div>
    {control>0 && <div className="ner-scores"><Scores label="Ваши проверки до" score={result.testBefore}/><Scores label="Ваши проверки после" score={result.testAfter}/></div>}
    <small>На обучающих примерах найдено {result.trainBefore.hits} → {result.trainAfter.hits} из {result.trainAfter.expected}.
      {!!result.unsupported && ' Границы не распознаны у '+result.unsupported+' меток.'}</small>
    {after.mistakes.length>0 && <details><summary>Посмотреть ошибки · {after.mistakes.length}</summary>
      <ul>{after.mistakes.slice(0,100).map(({entity,type,row},i)=><li key={i}>
        {type} · {labels[entity.kind]} · {row.name||'Контроль'} · <strong>{entity.value}</strong>
      </li>)}</ul>{after.mistakes.length>100 && <small>Показаны первые 100 ошибок.</small>}</details>}
    {blocked ? <p role="alert">Пропусков или лишних меток стало больше. Проверьте разметку и повторите обучение.</p>
      : <><p className="mc-muted">Включение изменит обработку новых приватных запросов всех пользователей сайта. Результаты контрольной выборки не гарантируют полное распознавание.</p>
      <button type="button" className="button primary" disabled={busy} onClick={publish}><ShieldCheck size={16}/>Включить для всех</button></>}
  </section>;
}

export default function NerStudio({api,active,execute,saving,revision,nerGuard}){
  const [release,setRelease]=useState(null);
  const [rows,setRows]=useState([]);
  const [index,setIndex]=useState(0);
  const [input,setInput]=useState('');
  const [test,setTest]=useState(false);
  const [result,setResult]=useState(null);
  const [status,setStatus]=useState('');
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  const [reload,setReload]=useState(0);
  const file=useRef(null),job=useRef(null),sequence=useRef(0);
  const current=rows[index];
  const checked=rows.filter(r=>r.reviewed);
  const count=checked.filter(r=>!r.test).length;
  const vault=useNerVault({api,active,rows,index,replace(data,position){
    for(const row of data)sequence.current=Math.max(sequence.current,parseInt(row.source,10));
    update(data);setIndex(position);
  }});
  const busy=!!status||saving||vault.busy;
  const unsaved=!!input || (vault.unlocked?vault.dirty:!!rows.length);
  useEffect(()=>{
    if(!active)return;
    const c=new AbortController();
    api(url,{signal:c.signal,cache:'no-store'}).then(data=>{
      if(!c.signal.aborted){
        unpack(data);
        setRelease(data);
      }
    }).catch(e=>{if(!c.signal.aborted)setError(e.message);});
    return ()=>c.abort();
  },[active,api,revision,reload]);
  useEffect(()=>()=>job.current?.abort(),[]);
  useEffect(()=>{
    if(!unsaved)return;
    const warn=e=>{e.preventDefault();e.returnValue='';};
    window.addEventListener('beforeunload',warn);
    if(nerGuard)nerGuard.current=()=>confirm('Выйти из центра моделей? Несохранённые изменения и текст в поле ввода будут потеряны.');
    return ()=>{
      if(nerGuard)nerGuard.current=null;
      window.removeEventListener('beforeunload',warn);
    };
  },[unsaved,nerGuard]);

  function update(data){
    setRows(data);setResult(null);setError('');setMessage('');
  }
  async function local(action){
    if(job.current || saving)return;
    const c=new AbortController();
    job.current=c;
    setMessage('');setError('');setStatus('Подготовка…');
    try{await action(c.signal);}
    catch(e){if(!c.signal.aborted)setError(e.message);}
    finally{job.current=null;setStatus('');}
  }
  function add(files){
    local(async signal=>{
      const added=[];
      const weights=unpack(release);
      for(const doc of files || [null]){
        const source=++sequence.current;
        const name=doc?.name||'Текст '+source;
        const json=doc && /\.jsonl$/i.test(name);
        setStatus('Читаю на устройстве · '+name);
        const text=!doc ? input : json ? await doc.text() : (await documentText(doc,{signal,stage:setStatus})).text;
        const pieces=json ? readExamples(text) : splitText(text).map(text=>({text}));
        for(let i=0;i<pieces.length;i++){
          if(i%20===0){
            setStatus('Размечаю · '+(i+1)+' из '+pieces.length);
            await new Promise(resolve=>setTimeout(resolve,0));
            signal.throwIfAborted();
          }
          const {text,entities}=pieces[i];
          const check=test||pieces[i].test===true;
          added.push({text,entities:entities??annotate(text,weights),reviewed:false,name,source:source+(check?'-check':'-train'),test:check,part:i+1});
        }
      }
      signal.throwIfAborted();
      update(rows.concat(added));setIndex(rows.length);
      if(!files)setInput('');
    });
  }
  function train(){
    local(async signal=>{
      setResult(null);
      const data=await fineTune(rows,reference,release,signal,p=>setStatus('Дообучение · '+p+' %'));
      signal.throwIfAborted();
      setResult(data);
    });
  }
  async function save(restore){
    const reset=restore!==undefined;
    const action=reset?'Вернуть модель «'+version(restore)+'»':'Включить новую модель';
    if(!confirm(action+' для всех пользователей сайта?'))return;
    setMessage('');setError('');setStatus('Подтверждение администратора…');
    try{
      const data=await execute(url+(reset?'/restore':''),{method:'POST',
        body:JSON.stringify(reset?{version:restore,revision:release.revision}:result.payload)});
      setResult(null);setReload(n=>n+1);setMessage('Активирована версия v'+data.revision+'.');
    }catch(e){setError(e.message);if(e.status===409)setReload(n=>n+1);}
    finally{setStatus('');}
  }
  function download(){
    if(!confirm('Сохранить проверенные фрагменты с исходным текстом без шифрования на этом устройстве?'))return;
    const a=document.createElement('a');
    const data=checked.map(({text,entities,test})=>JSON.stringify({text,entities,test})).join('\n')+'\n';
    a.href=URL.createObjectURL(new Blob([data],{type:'application/x-ndjson'}));
    a.download='aiagent-ner.jsonl';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  const select=i=>{setIndex(i);setError('');};
  return <div hidden={!active}>
    <div className="ner-heading ner-line">
      <div><h2>aiagent NER · {release?.weights?version(release.revision):'Встроенная модель'}</h2>
        <small>Разметка и обучение выполняются на устройстве. {vault.unlocked?'Автосохранение включено.':'Для продолжения работы на другом устройстве откройте личный набор.'}</small></div>
      {!!rows.length && <button className="button secondary" disabled={busy} onClick={()=>{
        if(confirm(vault.unlocked?'Очистить все примеры в редакторе и в наборе на сервере?':'Удалить все примеры из редактора?')){update([]);setInput('');setIndex(0);}
      }}>Очистить</button>}
    </div>
    {error && <p className="ner-feedback" role="alert">{error}</p>}
    {message && <p className="ner-feedback" role="status">{message}</p>}
    {status && <div className="ner-feedback ner-line" role="status">{status}
      {job.current && <button className="button secondary" onClick={()=>job.current?.abort()}>Остановить</button>}</div>}
    {vault.panel(!!status||saving)}
    {release && <div className="ner-layout">
      <div className="ner-stack">
        <section className="mc-card ner-card">
          <h2>Материалы</h2>
          <div className="ner-line">
            <select aria-label="Назначение новых документов" value={test?'test':'train'} disabled={busy} onChange={e=>setTest(e.target.value==='test')}>
              <option value="train">Для обучения</option><option value="test">Для проверки</option>
            </select>
            <input ref={file} type="file" hidden multiple accept={PRIVATE_FILE_ACCEPT+',.jsonl'} onChange={e=>{
              const files=Array.from(e.target.files);e.target.value='';if(files.length)add(files);
            }}/>
            <button type="button" className="button secondary" disabled={busy} onClick={()=>file.current.click()}><FileUp size={16}/>Выбрать файлы</button>
          </div>
          <textarea placeholder="Вставьте текст или перетащите сюда документ" aria-label="Исходный текст" rows={current?2:5} value={input}
            disabled={busy} spellCheck={false} autoComplete="off" onChange={e=>setInput(e.target.value)}
            onDragOver={e=>e.preventDefault()} onDrop={e=>{
              e.preventDefault();e.stopPropagation();
              if(!busy && e.dataTransfer.files.length)add(Array.from(e.dataTransfer.files));
            }}/>
          <div className="ner-line">
            <button className="button primary" disabled={busy||!input.trim()} onClick={()=>add()}><Highlighter size={16}/>Разметить текст</button>
            {!input && <button className="button secondary" disabled={busy} onClick={()=>setInput(example)}>Пример</button>}
          </div>
          <small>Word, PDF, таблицы, презентации, фото, текст или JSONL. Оригиналы остаются в браузере.</small>
        </section>
        {current && <section className="mc-card ner-card">
          <div className="ner-line">
            <h2>Фрагмент {index+1} из {rows.length}</h2>
            <button className="icon-button" disabled={busy||!index} aria-label="Предыдущий фрагмент" onClick={()=>select(index-1)}><ArrowLeft size={17}/></button>
            <button className="icon-button" disabled={busy||index>=rows.length-1} aria-label="Следующий фрагмент" onClick={()=>select(index+1)}><ArrowRight size={17}/></button>
          </div>
          <select aria-label="Выбрать фрагмент" value={index} disabled={busy} onChange={e=>select(+e.target.value)}>
            {rows.map((r,i)=><option key={i} value={i}>{r.reviewed?'✓ ':''}{r.test?'Проверка':'Обучение'} · {r.name} · {r.part}</option>)}
          </select>
          <Annotation key={current.source+'-'+current.part} row={current} busy={busy}
            change={next=>update(rows.map((r,i)=>i===index?next:r))}
            next={()=>{const i=rows.findIndex((r,j)=>j>index&&!r.reviewed);if(i>=0)select(i);}}/>
          <div className="ner-line">
            <button type="button" className="ner-link" disabled={busy} onClick={()=>update(rows.map(r=>r.source===current.source?{...r,test:!r.test}:r))}>
              {current.test?'В обучение':'В проверку'} · весь документ
            </button>
            <button type="button" className="ner-link" disabled={busy} onClick={()=>{
              const rest=rows.filter((_,i)=>i!==index);
              update(rest);select(Math.max(0,Math.min(index,rest.length-1)));
            }}>Убрать фрагмент</button>
          </div>
        </section>}
      </div>
      <div className="ner-stack">
        <section className="mc-card ner-card">
          <h2>Дообучение</h2>
          <div className="ner-scores"><div><small>Проверено</small><strong>{checked.length} из {rows.length}</strong></div>
            <div><small>Для обучения</small><strong>{count}</strong></div></div>
          <p>В обучение попадут только подтверждённые фрагменты. В контрольном наборе {reference.length} синтетических примера. Добавьте отдельный документ для оценки на своих данных.</p>
          <div className="ner-line"><button className="button primary" disabled={!count||busy} onClick={train}><Play size={15}/>Дообучить</button>
            <button className="button secondary" disabled={!checked.length||busy} onClick={download}><Download size={15}/>Экспорт JSONL</button></div>
          <small>На сервер при публикации передаются только числовые веса и показатели качества.</small>
        </section>
        {result && result.payload.revision===release.revision && <Comparison result={result} busy={busy} publish={()=>save()}/>}
        <section className="mc-card ner-card">
          <h2 className="mc-line"><History size={17}/>Версии</h2>
          {!release.history.length && <p>Используется поставляемая с aiagent модель.</p>}
          {release.history.map(({version:n,time,restored,hits,expected})=><div key={n} className="ner-version">
            <div><strong>v{n}{n===release.revision?' · активна':''}</strong>
              <small>{new Date(time*1000).toLocaleString('ru-RU')}{restored!=null?' · из '+version(restored):' · найдено '+hits+' из '+expected}</small></div>
            {n!==release.revision && <button aria-label={'Вернуть v'+n} className="icon-button" disabled={busy} onClick={()=>save(n)}><RotateCcw size={16}/></button>}
          </div>)}
          {release.weights && <button type="button" className="ner-link" disabled={busy} onClick={()=>save(0)}>Вернуть встроенную модель</button>}
        </section>
      </div>
    </div>}
  </div>;
}
