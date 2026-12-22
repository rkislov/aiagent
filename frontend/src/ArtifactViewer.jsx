import React, {useMemo, useState} from 'react';
import {ArrowDown, ArrowUp, ArrowUpDown, ChartColumn, ChartLine, ChartPie, ChevronLeft,
  ChevronRight, Download, Search, ShieldCheck, Table2} from 'lucide-react';
import Markdown from './Markdown';
import Diagram from './Diagram';
import {parseDiagram} from './diagram-format.js';
import {ARTIFACT_MAX, numeric, parseChart, parseTable, safeCSV, slidePages, tableRows} from './artifact-content';

const shapes = [['bar','Столбцы',ChartColumn],['line','Линия',ChartLine],['pie','Круг',ChartPie]];
const palette = ['#7868e5','#18a396','#ed9956','#488acf','#d4658c','#90ae43','#aa67be','#d5b44d'];
const number = new Intl.NumberFormat('ru-RU',{maximumSignificantDigits:15});
const axis = new Intl.NumberFormat('ru-RU',{notation:'compact',maximumSignificantDigits:3});

function Graphic({values,labels,title,type='bar',children,onShape}) {
  const [shape,setShape]=useState(type);
  const [focus,setFocus]=useState(0);
  const selected=Math.min(focus,values.length-1);
  const min=Math.min(0,...values), max=Math.max(0,...values);
  const total=values.reduce((sum,n)=>sum+n,0);
  const pie=min>=0 && total>0;
  const mode=shape==='pie'&&!pie?'bar':shape;
  const step=334/values.length;
  const width=Math.min(step*.68,62);
  const x=i=>58+step*(i+.5);
  const y=value=>175-160*((value-min)/(max-min||1));
  const color=i=>mode==='pie'?palette[i%palette.length]:'var(--accent)';
  let offset=0;
  return <div className="av-graph">
    {title && <strong>{title}</strong>}
    <div className="av-row">
      {children}
      <div role="group" aria-label="Вид диаграммы" className="av-switch">
        {shapes.map(([id,label,Icon])=><button type="button" key={id} disabled={id==='pie'&&!pie}
          title={id==='pie'&&!pie?'Для круга нужны неотрицательные значения с суммой больше нуля.':label}
          aria-label={label} aria-pressed={id===mode} onClick={()=>{
            if(onShape){if(id!==type)onShape(id);}
            else setShape(id);
          }}><Icon size={16}/></button>)}
      </div>
    </div>
    <div className="av-readout"><span>{labels[selected]}</span><b>{number.format(values[selected])}</b>
      {mode==='pie'&&<small>{number.format(Math.round(values[selected]/total*1000)/10)} %</small>}</div>
    <svg viewBox="0 0 400 210" role="img" aria-label={title||'Диаграмма. Значения доступны под графиком.'}>
      {mode==='pie' ? values.map((value,i)=>{
        const start=offset, size=value/total*100;
        offset+=size;
        return <circle key={i} cx="200" cy="105" r="77" fill="none" transform="rotate(-90 200 105)"
          stroke={color(i)} strokeWidth={i===selected?47:38} pathLength="100"
          strokeDasharray={size+' 100'} strokeDashoffset={-start} onMouseEnter={()=>setFocus(i)}
          onClick={()=>setFocus(i)}><title>{labels[i]}</title></circle>;
      }) : <>
        {(max===min?[0]:[max,(max+min)/2,min]).map((v,i)=><g key={i}>
          <line x1="58" x2="392" y1={y(v)} y2={y(v)} stroke="var(--border)" strokeDasharray="3 4"/>
          <text x="52" y={y(v)+4} textAnchor="end">{axis.format(v)}</text>
        </g>)}
        <line x1="58" x2="392" y1={y(0)} y2={y(0)} stroke="var(--muted)" strokeOpacity=".6"/>
        {mode==='line' && <polyline fill="none" stroke="var(--accent)" strokeLinejoin="round" strokeWidth="2.5"
          points={values.map((v,i)=>x(i)+','+y(v)).join(' ')}/>}
        {values.map((v,i)=><g key={i} onMouseEnter={()=>setFocus(i)} onClick={()=>setFocus(i)}>
          <title>{labels[i]} · {number.format(v)}</title>
          {mode==='line'?<circle cx={x(i)} cy={y(v)} r={selected===i?5:3} fill={color(i)} stroke="var(--surface)"/>:
            <rect x={x(i)-width/2} y={Math.min(y(v),y(0))} width={width} height={Math.max(1,Math.abs(y(v)-y(0)))}
              rx="3" fill={color(i)} opacity={selected===i?1:.58}/>}
          {i%Math.ceil(values.length/5)===0&&<text x={Math.max(78,Math.min(372,x(i)))} y="198" textAnchor="middle">
            {labels[i].length>7?labels[i].slice(0,6)+'…':labels[i]}
          </text>}
          <rect fill="transparent" x={x(i)-step/2} width={step} height="205"/>
        </g>)}
      </>}
    </svg>
    <div className="av-values" role="group" aria-label="Значения">
      {values.map((n,i)=><button type="button" key={i} aria-pressed={selected===i} title={labels[i]}
        onClick={()=>setFocus(i)} onFocus={()=>setFocus(i)}>
        <i style={{background:color(i)}}/><span>{labels[i]}</span>{number.format(n)}
      </button>)}
    </div>
  </div>;
}

function Pager({page,total,change,label}) {
  return <div className="av-row av-pages">
    <button type="button" aria-label="Назад" disabled={!page} onClick={()=>change(page-1)}><ChevronLeft size={16}/></button>
    <span>{label} {page+1} / {total}</span>
    <button type="button" aria-label="Вперёд" disabled={page+1>=total} onClick={()=>change(page+1)}><ChevronRight size={16}/></button>
  </div>;
}

function Slides({pages}) {
  const [page,change]=useState(0);
  return <div className="av-slides" tabIndex={0} aria-label="Презентация" onKeyDown={event=>{
    if(event.key==='ArrowRight')change(Math.min(page+1,pages.length-1));
    else if(event.key==='ArrowLeft')change(Math.max(page-1,0));
    else return;
    event.preventDefault();
    event.stopPropagation();
  }}>
    <div className="av-slide" aria-live="polite">
      <span>{String(page+1).padStart(2,'0')}</span>
      <Markdown text={pages[page]}/>
    </div>
    <Pager page={page} total={pages.length} change={change} label="Слайд"/>
  </div>;
}

function downloadCSV(header,rows) {
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([safeCSV([header,...rows])],{type:'text/csv;charset=utf-8'}));
  link.download='Таблица.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),10000);
}

const pageSize=20;

function Table({header,rows}) {
  const [sort,setSort]=useState(null);
  const [query,filter]=useState('');
  const [page,change]=useState(0);
  const [column,select]=useState(null);
  const fields=useMemo(()=>header.map((_,i)=>i).filter(i=>rows.every(row=>numeric(row[i])!==null)),[header,rows]);
  const shown=useMemo(()=>tableRows(rows,query,sort),[rows,query,sort]);
  const slice=shown.slice(page*pageSize,page*pageSize+pageSize);
  const chart=column!==null;
  return <div className="av-table">
    <div className="av-row">
      <div className="av-search"><Search size={15}/>
        <input type="search" aria-label="Поиск по таблице" placeholder="Поиск по таблице" value={query}
          onChange={e=>{filter(e.target.value);change(0);}}/>
      </div>
      {!!fields.length && <button type="button" aria-pressed={chart} onClick={()=>select(chart?null:fields.find(i=>i>0)??0)}>
        {chart?<><Table2 size={15}/>Таблица</>:<><ChartColumn size={15}/>Диаграмма</>}
      </button>}
      <button type="button" disabled={!shown.length} title="Скачать все отфильтрованные строки"
        onClick={()=>downloadCSV(header,shown)}><Download size={15}/>CSV</button>
    </div>
    <div className="av-row">
      <small role="status">{shown.length?<>Строки {page*pageSize+1}–{page*pageSize+slice.length} из {shown.length}</>:'Совпадений нет'}</small>
      {shown.length>pageSize && <Pager {...{page,change}} total={Math.ceil(shown.length/pageSize)} label="Страница"/>}
    </div>
    {chart ? !!slice.length && <Graphic labels={slice.map((r,i)=>(column?r[0]:r[1]) || String(page*pageSize+i+1))}
      values={slice.map(r=>numeric(r[column]))}>
      <select value={column} onChange={e=>select(Number(e.target.value))} aria-label="Столбец диаграммы">
        {fields.map(i=><option key={i} value={i}>{header[i] || 'Столбец '+(i+1)}</option>)}
      </select>
    </Graphic> : <div className="av-scroll" tabIndex={0}>
      <table>
        <thead><tr>{header.map((cell,i)=>{
          const dir=sort?.column===i?sort.dir:0;
          const Icon=dir===1?ArrowUp:dir===-1?ArrowDown:ArrowUpDown;
          return <th key={i} scope="col" aria-sort={dir===1?'ascending':dir===-1?'descending':'none'}>
            <button type="button" onClick={()=>{setSort(dir===-1?null:{column:i,dir:dir===1?-1:1});change(0);}}>
              {cell || 'Столбец '+(i+1)}<Icon size={13}/>
            </button>
          </th>;
        })}</tr></thead>
        <tbody>{slice.map((row,i)=><tr key={i}>
          {row.map((cell,j)=><td key={j} className={fields.includes(j)?'av-num':''}>{cell}</td>)}
        </tr>)}</tbody>
      </table>
    </div>}
  </div>;
}

const tags = new Set(('div p h1 h2 h3 h4 h5 h6 strong em b i s u blockquote pre code sup sub span '+
  'ul ol li dl dt dd table thead tbody tfoot tr th td caption br hr').split(' '));
const containers = new Set(['section','article','main','header','footer','figure','figcaption','aside','a','body']);

function staticHTML(source) {
  // Template contents live in a separate, inert document. Nothing parsed is mounted.
  // Rebuild text and a small set of structural tags with no source attributes at all.
  const template=document.implementation.createHTMLDocument().createElement('template');
  template.innerHTML=source;
  let count=0;
  function clean(nodes,depth) {
    return Array.from(nodes,(node,key)=>{
      if (++count>5000 || depth>32) throw Error('Слишком сложная структура HTML для предпросмотра.');
      if (node.nodeType===3) return node.nodeValue;
      if (node.nodeType!==1 || node.namespaceURI!=='http://www.w3.org/1999/xhtml') return null;
      const name=node.localName;
      if (containers.has(name)) return <React.Fragment key={key}>{clean(node.childNodes,depth+1)}</React.Fragment>;
      if (!tags.has(name)) return null;
      return React.createElement(name,{key},node.hasChildNodes()?clean(node.childNodes,depth+1):undefined);
    });
  }
  return clean(template.content.childNodes,0);
}

function preview(kind,content,onShape,onDiagram) {
  if (!content.trim()) return <small>Здесь появится результат.</small>;
  if (content.length>ARTIFACT_MAX) throw Error('Текст слишком большой для просмотра.');
  switch(kind) {
    case 'diagram': return <Diagram graph={parseDiagram(content)} onChange={onDiagram}/>;
    case 'table': return <Table {...parseTable(content)}/>;
    case 'chart': {
      const chart=parseChart(content);
      return <Graphic key={chart.type} {...chart} onShape={onShape}/>;
    }
    case 'presentation': return <Slides pages={slidePages(content)}/>;
    case 'html': return <>
      <small className="av-hint"><ShieldCheck size={15}/>Показана только разметка. Стили, ссылки и скрипты отключены.</small>
      <div className="markdown-body">{staticHTML(content)}</div>
    </>;
    case 'markdown': return <Markdown text={content}/>;
    default: return <pre className="av-code"><code>{content}</code></pre>;
  }
}

export function ArtifactViewer({kind,content,onShape,onDiagram}) {
  const view=useMemo(()=>{
    try {return preview(kind,content,onShape,onDiagram);}
    catch(error) {return <p role="alert">{error.message}</p>;}
  },[kind,content,onShape,onDiagram]);
  return <div key={kind==='diagram'?kind:content} className="artifact-viewer">{view}</div>;
}

export default ArtifactViewer;
