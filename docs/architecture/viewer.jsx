import React, {useEffect, useState} from 'react'
import {createRoot} from 'react-dom/client'
import Diagram from '../../frontend/src/Diagram.jsx'


const {routes, modules, graphs, pages, openapi} = JSON.parse(document.getElementById('data').textContent)
const chapters = pages.map((p,i)=>({...p, id:String(i+1)}))
const nav = [...chapters, {title:'14 · Каталог API', id:'api'}, {title:'15 · Импорты Python', id:'modules'}]
const lower = text => text.toLocaleLowerCase('ru')
const matches = (entry, q) => lower(JSON.stringify(entry)).includes(lower(q.trim()))

function save(name, value) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([JSON.stringify(value,null,2)], {type:'application/json'}))
  a.download = name+'.json'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}

function Editor({name, chooser}) {
  const [graph,setGraph] = useState(graphs[name])
  const [version, reset] = useState(0)
  return <section className="editor">
    <div className="tools">{chooser || <strong>{graph.title}</strong>}
      <button onClick={()=>save(name,graph)}>Скачать JSON</button>
      <button onClick={()=>{setGraph(graphs[name]);reset(version+1)}}>Сбросить</button>
    </div>
    {name.startsWith('private')&&<div className="ner-note">
      <strong>aiagent NER работает в браузере.</strong> Модель анализа получает текст с метками вместо найденных данных.
      {name==='private_trusted'?' Доверенная модель разметки получает исходный текст.':' Браузер сам возвращает исходные значения в ответ.'}
      <small>Проверьте разметку. Автоматический поиск может пропустить данные.</small>
    </div>}
    <Diagram key={version} graph={graph} onChange={s=>setGraph(JSON.parse(s))}/>
    <p className="tip">Выберите стрелку для пояснения. Узлы можно перемещать. Скачайте JSON, чтобы сохранить правки.</p>
  </section>
}

function Gallery() {
  const [name,choose] = useState('private')
  const chapter = chapters.find(p=>p.parts.includes(name))
  useEffect(()=>{
    if (window.parent === window) return
    const observer = new ResizeObserver(()=>{
      window.parent.postMessage({type:'diagram-height',height:document.getElementById('root').offsetHeight},location.origin)
    })
    observer.observe(document.getElementById('root'))
    return ()=>observer.disconnect()
  },[])
  return <div className="gallery">
    <Editor key={name} name={name} chooser={<select aria-label="Выберите схему" value={name} onChange={e=>choose(e.target.value)}>
      {Object.entries(graphs).sort((a,b)=>a[1].title.localeCompare(b[1].title)).map(([key,graph])=>
        <option key={key} value={key}>{graph.title}</option>)}
    </select>}/>
    <a className="chapter" href={'./#'+chapter.id} target="_top">Читать главу «{chapter.title.slice(5)}» →</a>
  </div>
}

function Catalog({api}) {
  const [q,query] = useState(''), [method,choose] = useState('')
  const entries = (api?routes:modules).filter(row=>(!method || row.method===method) && matches(row,q))
  return <>
    <p>{api?'Контракты FastAPI. Откройте операцию, чтобы увидеть обработчик и схему запроса.':'Внутренние импорты по синтаксическим деревьям. Входящие показывают, какие модули зависят от выбранного.'}</p>
    <div className="tools">
      <input type="search" aria-label="Поиск по каталогу" placeholder={api?'Путь, обработчик или схема':'Путь или зависимость'} value={q} onChange={e=>query(e.target.value)}/>
      {api&&<select aria-label="Метод" value={method} onChange={e=>choose(e.target.value)}>
        <option value="">Все методы</option>{['GET','POST','PUT','DELETE'].map(m=><option key={m}>{m}</option>)}
      </select>}
      <button onClick={()=>api?save('openapi',openapi):save('modules',modules)}>{api?'Скачать OpenAPI':'Скачать JSON'}</button>
    </div>
    <p className="tip">Найдено {entries.length} из {api?routes.length:modules.length}</p>
    {entries.map(r=>api?<details key={r.method+r.path}>
      <summary><b className={r.method}>{r.method}</b> {r.path}</summary>
      <p><code>{r.file}:{r.line}</code> · {r.symbol}</p>
      <p>Параметры · {r.params.join(', ')||'—'}<br/>Ответы OpenAPI · {r.responses.join(', ')}<br/>Схема JSON · {r.body||'—'}</p>
      {r.body&&<pre>{JSON.stringify(openapi.components.schemas[r.body],null,2)}</pre>}
    </details>:<details key={r.path}>
      <summary>{r.path} <small> · {r.lines} строк · ↓ {r.uses} · ↑ {r.imports.length}</small></summary>
      <p>Входящие</p><pre>{modules.filter(m=>m.imports.includes(r.path)).map(m=>m.path).join('\n')||'—'}</pre>
      <p>Исходящие</p><pre>{r.imports.join('\n')||'—'}</pre>
    </details>)}
  </>
}

function Reader() {
  const [id,select] = useState(location.hash.slice(1)), [q,filter] = useState('')
  const [expanded,toggle] = useState(false)
  const index = Math.max(0,nav.findIndex(p=>p.id===id))
  const current = nav[index]
  useEffect(()=>{
    function navigate(){ select(location.hash.slice(1)); window.scrollTo(0,0);toggle(false) }
    addEventListener('hashchange',navigate)
    return ()=>removeEventListener('hashchange',navigate)
  },[])
  return <>
    <aside className={expanded?'open':''}>
      <header><span>aiagent<i>.</i></span><code>fa23159</code>
      <button onClick={()=>toggle(!expanded)}>{expanded?'Закрыть':'Разделы'}</button></header>
      <nav>
        {location.protocol==='https:'&&<a href="../#architecture">← На сайт aiagent</a>}
        <input type="search" value={q} placeholder="Поиск по главам" aria-label="Поиск по главам" onChange={e=>filter(e.target.value)}/>
        {nav.map(p=>matches(p,q)||(!p.parts&&matches(p.id==='api'?routes:modules,q))?
          <a aria-current={current===p?'page':undefined} href={'#'+p.id} key={p.id} onClick={()=>toggle(false)}>
            <span>{p.title.slice(0,2)}</span>{p.title.slice(5)}</a>:null)}
      </nav>
    </aside>
    <main>
      <div className="kicker">Техническая документация <span>22.12.2026</span></div>
      {chapters.map((p,n)=><article key={p.id} hidden={current!==p}>
        <h1>{p.title.slice(5)}</h1>
        {n===0&&<div className="stats"><a href="#modules">190 модулей ↗</a><a href="#api">276 операций API ↗</a><a href="#12">6 улучшений ↗</a></div>}
        {p.parts.map((s,i)=>i%2?<Editor key={s} name={s}/>:<div key={i} dangerouslySetInnerHTML={{__html:s}}/>)}
      </article>)}
      {!current.parts&&<section className="catalog"><h1>{current.title.slice(5)}</h1><Catalog key={id} api={id==='api'}/></section>}
      <footer>
        {index>0&&<a href={'#'+nav[index-1].id}>← Назад</a>}
        <button onClick={()=>window.print()}>Печать 13 глав</button>
        {index+1<nav.length&&<a href={'#'+nav[index+1].id}>{nav[index+1].title.slice(5)} →</a>}
      </footer>
    </main>
  </>
}
createRoot(document.getElementById('root')).render(
  location.search==='?gallery' && location.protocol!=='file:' ? <Gallery/> : <Reader/>
)
