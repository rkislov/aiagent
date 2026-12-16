import React, {useLayoutEffect, useMemo, useRef, useState} from 'react';
import {ChevronDown, ChevronLeft, ChevronRight, ChevronUp, CircleCheck, Info, ListFilter} from 'lucide-react';
import {changePosition, diffPages} from './document-diff';

const labels = {replace:'Изменено',insert:'Добавлено',delete:'Удалено'};

function TextBlock({row,index,active}) {
  const {kind,before,after,runs} = row;
  const moved = before && after && before !== after;
  return <div className="doc-diff-block" data-kind={kind} data-index={index} aria-current={active?'true':undefined}>
    <small>
      {kind!=='equal' && <strong>{labels[kind]}</strong>}
      {moved ? 'Блок '+before+' → '+after : 'Блок '+(before ?? after)}
    </small>
    <p>{runs.map(([tag,value],i)=>tag==='ins'?<ins key={i}>{value}</ins>:tag==='del'?<del key={i}>{value}</del>:value)}</p>
  </div>;
}

export default function DocumentDiff({data}) {
  const {rows, counts, warnings=[]} = data;
  const total = counts.insert + counts.delete + counts.replace;
  const [folded,setFolded] = useState(total > 0);
  const [focus,setFocus] = useState(null);
  const area = useRef(null);
  const {pages,changes} = useMemo(()=>diffPages(rows,folded),[rows,folded]);
  const anchor = focus?.index ?? changes[0] ?? 0;
  const position = changePosition(changes,anchor);
  const page = Math.max(0,pages.findIndex(part=>part[part.length-1].index >= anchor));
  const blocks = pages[page] || [];
  const tail = blocks.length ? rows.length - blocks[blocks.length-1].index - 1 : 0;
  function show(index,top=false) {
    setFocus({index,top});
  }
  useLayoutEffect(()=>{
    const list = area.current;
    if (!focus || focus.top) {
      list.scrollTop=0;
      return;
    }
    const block = list.querySelector('[data-index="'+focus.index+'"]');
    if (!block) return;
    // Keep the surrounding chat and modal at their own scroll positions.
    const delta = block.getBoundingClientRect().top - list.getBoundingClientRect().top;
    list.scrollTop += delta - Math.max(8,(list.clientHeight - block.offsetHeight)/2);
  },[focus]);
  function toggle() {
    show(folded || position.number ? anchor : position.next);
    setFolded(!folded);
  }
  function keyboard(event) {
    if (!total || !event.altKey || !['ArrowUp','ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    show(event.key==='ArrowUp'?position.previous:position.next);
  }
  function gap(start,length) {
    return <button type="button" className="doc-diff-gap" onClick={()=>{
      setFolded(false);
      show(start);
      area.current.focus({preventScroll:true});
    }} title="Показать в полном тексте">Без изменений · {length}</button>;
  }
  return <section className="doc-diff" aria-label="Сравнение текста" onKeyDown={keyboard}>
    {total>0&&<div className="doc-diff-bar">
      <div className="doc-diff-counts" role="group" aria-label="Количество блоков">
        {Object.keys(labels).filter(key=>counts[key]>0).map(key=>
          <span key={key} data-kind={key}>{labels[key]} <b>{counts[key]}</b></span>)}
      </div>
      <div className="doc-diff-tools">
        {total<rows.length&&<button type="button" aria-pressed={folded} onClick={toggle}>
          <ListFilter size={15} aria-hidden="true"/>Только правки
        </button>}
        <div className="doc-diff-nav">
          <button type="button" aria-label="Предыдущая правка" title="Предыдущая правка · Alt + ↑"
            aria-keyshortcuts="Alt+ArrowUp" onClick={()=>show(position.previous)}><ChevronUp size={17}/></button>
          <output aria-label="Номер правки">{position.number||'–'} из {total}</output>
          <button type="button" aria-label="Следующая правка" title="Следующая правка · Alt + ↓"
            aria-keyshortcuts="Alt+ArrowDown" onClick={()=>show(position.next)}><ChevronDown size={17}/></button>
        </div>
      </div>
    </div>}
    <div className="doc-diff-body" ref={area} tabIndex={0} role="region" aria-label="Сравниваемые блоки">
      {warnings.map((warning,i)=><p key={i} className="doc-diff-note"><Info size={15} aria-hidden="true"/>{warning}</p>)}
      {!total&&<p className="doc-diff-same" role="status"><CircleCheck size={18} aria-hidden="true"/>В доступном тексте отличий нет</p>}
      {blocks.map(({index,skipped})=><React.Fragment key={index}>
        {skipped>0&&gap(index-skipped,skipped)}
        <TextBlock row={rows[index]} index={index} active={position.number>0&&anchor===index}/>
      </React.Fragment>)}
      {folded&&page===pages.length-1&&tail>0&&gap(rows.length-tail,tail)}
    </div>
    {pages.length>1&&<div className="doc-diff-pages">
      <button type="button" aria-label="Предыдущая часть" disabled={!page}
        onClick={()=>show(pages[page-1][0].index,true)}><ChevronLeft size={16}/></button>
      <output>Часть {page+1} из {pages.length}</output>
      <button type="button" aria-label="Следующая часть" disabled={page===pages.length-1}
        onClick={()=>show(pages[page+1][0].index,true)}><ChevronRight size={16}/></button>
    </div>}
  </section>;
}
