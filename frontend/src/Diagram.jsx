import React,{useId,useRef,useState} from 'react';
import {Download,Minus,Plus,Scan,Trash2,Workflow} from 'lucide-react';
import {drawio,edgeLanes,height,layout,mermaid,nodeTypes,width} from './diagram-format.js';

function saveFile(name,data){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(data);link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
async function exportGraph(graph,svg,format){
  const title=(graph.title||'Схема').replace(/[\\/:*?"<>|\u202a-\u202e\u2066-\u2069]/g,' ').slice(0,100);
  if(format==='drawio'||format==='mmd'){
    saveFile(title+'.'+format,new Blob([format==='drawio'?drawio(graph):mermaid(graph)],{type:'text/plain;charset=utf-8'}));
    return;
  }
  const copy=svg.cloneNode(true);
  const {width:w,height:h}=svg.viewBox.baseVal;
  copy.removeAttribute('style');copy.setAttribute('width',w);copy.setAttribute('height',h);
  copy.querySelectorAll('[data-selection]').forEach(n=>n.remove());
  const file=new Blob([new XMLSerializer().serializeToString(copy)],{type:'image/svg+xml;charset=utf-8'});
  if(format==='svg'){saveFile(title+'.svg',file);return;}
  const img=new Image(),url=URL.createObjectURL(file);
  try{
    img.src=url;await img.decode();
    const canvas=document.createElement('canvas'), scale=Math.min(2,4096/Math.max(w,h));
    canvas.width=w*scale;canvas.height=h*scale;
    const ctx=canvas.getContext('2d');
    ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(img,0,0,canvas.width,canvas.height);
    const png=await new Promise(resolve=>canvas.toBlob(resolve));
    if(!png)throw Error();
    saveFile(title+'.png',png);
  }finally{URL.revokeObjectURL(url);}
}

function Connector({a,b,label,marker,selected,select,lane,number}){
  const dx=b.x-a.x,dy=b.y-a.y,vertical=Math.abs(dy)*width>=Math.abs(dx)*height;
  const x1=a.x+width/2+(vertical?lane*width:Math.sign(dx)*width/2);
  const y1=a.y+height/2+(vertical?Math.sign(dy)*height/2:lane*height);
  const x2=b.x+width/2+(vertical?lane*width:-Math.sign(dx)*width/2);
  const y2=b.y+height/2+(vertical?-Math.sign(dy)*height/2:lane*height);
  const x=(x1+x2)/2,y=(y1+y2)/2;
  const path='M'+x1+' '+y1+' C'+(vertical?[x1,y,x2,y]:[x,y1,x,y2]).join(' ')+' '+x2+' '+y2;
  return <g onClick={select} className="dg-link">
    <title>{a.label+' → '+b.label+' '+label}</title>
    <path d={path} fill="none" stroke="#71819c" strokeWidth="1.8" markerEnd={'url(#'+marker+')'}/>
    <path d={path} stroke="transparent" strokeWidth="16" fill="none"/>
    {selected&&<path data-selection="" d={path} stroke="#6b50ef" strokeWidth="3" fill="none"/>}
    {number?<g>
      <circle cx={x} cy={y} r="10" fill={selected?'#5944c9':'#374a69'} stroke="white" strokeWidth="1.5"/>
      <text x={x} y={y+3.5} fontSize="10" fontWeight="bold" fill="white" textAnchor="middle">{number}</text>
    </g>:label&&<text x={x} y={y+4} fontSize="12" fill="#394460" textAnchor="middle" stroke="white" strokeWidth="5"
      paintOrder="stroke" strokeLinejoin="round">{label.length>22?[label.slice(0,20),label.slice(20)].map((s,i)=><tspan key={i} x={x} y={y-3+14*i}>{s}</tspan>):label}</text>}
  </g>;
}

function Caption({text}){
  const lines=[];
  let line='';
  for(const word of text.split(/\s+/)){
    if(line&&line.length+word.length>20){lines.push(line);line='';}
    line+=(line?' ':'')+word;
    while(line.length>21){lines.push(line.slice(0,21));line=line.slice(21);}
  }
  if(line)lines.push(line);
  return lines.slice(0,3).map((s,i)=><text key={i} x="14" y={44+i*16} fontSize="13" fontWeight="600"
    fill="#1e2c47" textLength={s.length>20?165:undefined} lengthAdjust="spacingAndGlyphs">{i===2&&lines.length>3?s+'…':s}</text>);
}

export default function Diagram({graph,onChange}){
  const marker='arrow'+useId().replace(/\W/g,'');
  const svg=useRef(null),drag=useRef(null);
  const [offset,setOffset]=useState(null), [selection,select]=useState(null);
  const [zoom,setZoom]=useState(1),[format,setFormat]=useState('svg'),[error,setError]=useState('');
  const current=layout(graph);
  const nodes=current.nodes.map(n=>offset?.id===n.id?{...n,...offset}:n);
  const map=new Map(nodes.map(n=>[n.id,n]));
  const lanes=edgeLanes(graph.edges);
  const numbered=graph.edges.length>10||lanes.some(Boolean);
  const w=Math.max(numbered?380:0,Math.max(...current.nodes.map(n=>n.x))+width+22);
  const bottom=Math.max(...current.nodes.map(n=>n.y))+height+22;
  const cols=w>=730?2:1;
  const h=bottom+(numbered?Math.ceil(graph.edges.length/cols)*26+26:0);
  const node=map.get(selection),edge=typeof selection==='number'?graph.edges[selection]:null;
  function change(next){onChange(JSON.stringify(next,null,2));}
  function update(patch){
    if(node)change({...current,nodes:nodes.map(n=>n.id===node.id?{...n,...patch}:n)});
    else change({...current,edges:graph.edges.map((e,i)=>i===selection?{...e,...patch,evidence:undefined}:e)});
  }
  function addNode(){
    let i=nodes.length+1;
    while(map.has('n'+i))i++;
    const id='n'+i;
    change({...current,nodes:[...nodes,{id,label:'Новый узел',type:'service',x:22,y:Math.min(6000,h)}]});
    select(id);
  }
  function remove(){
    if(node)change({...current,nodes:nodes.filter(n=>n!==node),edges:graph.edges.filter(e=>e.from!==node.id&&e.to!==node.id)});
    else change({...current,edges:graph.edges.filter((_,i)=>i!==selection)});
    select(null);
  }
  function start(e,n){
    if(e.button!==0)return;
    select(n.id);
    if(!onChange)return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current={n,x:e.clientX,y:e.clientY,ratio:w/svg.current.getBoundingClientRect().width};
  }
  function move(e){
    if(!drag.current)return;
    const {n,x,y,ratio}=drag.current;
    const clamp=v=>Math.max(0,Math.min(6000,Math.round(v)));
    setOffset({id:n.id,x:clamp(n.x+(e.clientX-x)*ratio),y:clamp(n.y+(e.clientY-y)*ratio)});
  }
  function finish(){
    if(drag.current&&offset&&onChange)change({...current,nodes});
    drag.current=null;setOffset(null);
  }
  const choices=(except)=>nodes.filter(n=>n.id!==except).map(n=><option key={n.id} value={n.id}>{n.label}</option>);
  return <section className="dg" aria-label="Интерактивная схема">
    <div className="dg-bar">
      <button type="button" title="Уменьшить" disabled={zoom<=.5} onClick={()=>setZoom(zoom-.25)}><Minus size={15}/></button>
      <button type="button" title="Вписать" onClick={()=>setZoom(1)}><Scan size={15}/>{Math.round(zoom*100)}%</button>
      <button type="button" title="Увеличить" disabled={zoom>=4} onClick={()=>setZoom(zoom+.25)}><Plus size={15}/></button>
      {onChange&&<><button type="button" title="Авторасстановка" onClick={()=>change(layout(graph,true))}><Workflow size={16}/></button>
        <button type="button" disabled={nodes.length>=40} onClick={addNode}><Plus size={14}/>Узел</button></>}
      <div className="dg-export">
        <select aria-label="Экспорт схемы" value={format} onChange={e=>setFormat(e.target.value)}>
          <option value="svg">SVG</option><option value="png">PNG</option><option value="drawio">Draw.io</option><option value="mmd">Mermaid</option>
        </select>
        <button type="button" title="Скачать схему" onClick={()=>{setError('');exportGraph(current,svg.current,format).catch(()=>setError('Не удалось сохранить схему. Попробуйте SVG.'));}}><Download size={16}/></button>
      </div>
    </div>
    {error&&<small role="alert">{error}</small>}
    <div className="dg-stage">
      <svg ref={svg} viewBox={'0 0 '+w+' '+h} style={{width:'min('+zoom*100+'%, '+w*1.25*zoom+'px)'}} fontFamily="Arial, sans-serif" aria-label={graph.title||'Схема'}
        onPointerMove={move} onPointerUp={finish} onPointerCancel={()=>{drag.current=null;setOffset(null);}}
        onClick={e=>{if(e.target===svg.current)select(null);}}>
        <defs><marker id={marker} viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path fill="#71819c" d="M0 0 L10 5 L0 10 Z"/></marker></defs>
        {graph.edges.map((e,i)=><Connector key={i} marker={marker} lane={lanes[i]} number={numbered?i+1:null} a={map.get(e.from)} b={map.get(e.to)} label={e.label}
          selected={selection===i} select={()=>select(i)}/>)}
        {nodes.map(n=>{
          const [type,color]=nodeTypes[n.type];
          return <g key={n.id} transform={'translate('+n.x+' '+n.y+')'} className="dg-node" onPointerDown={e=>start(e,n)}>
            <title>{n.label}</title>
            {selection===n.id&&<rect data-selection="" x="-4" y="-4" width={width+8} height={height+8} rx="17" stroke={color} fill="none" strokeWidth="2"/>}
            <rect width={width} height={height} rx="14" fill="#fff" stroke={color} strokeWidth="1.5"/>
            <circle cx="18" cy="19" r="4" fill={color}/><text x="29" y="23" fontSize="12" fill={color}>{type}</text>
            <Caption text={n.label}/>
          </g>;
        })}
        {numbered&&<g transform={'translate(0 '+bottom+')'}>
          <rect x="8" width={w-16} height={h-bottom-8} fill="#f3f6fb" rx="14"/>
          {graph.edges.map((e,i)=>{
            const title=map.get(e.from).label+' → '+map.get(e.to).label;
            const label=e.label||title;
            return <g className="dg-link" key={i} onClick={()=>select(i)}
              transform={'translate('+(30+i%cols*(w-20)/cols)+' '+(22+Math.floor(i/cols)*26)+')'}>
              <title>{title}</title>
              <circle r="10" fill={selection===i?'#5944c9':'#374a69'}/>
              <text y="3.5" fontSize="10" fontWeight="bold" fill="white" textAnchor="middle">{i+1}</text>
              <text x="16" y="4" fontSize="12" fill="#24324a">{label.length>40?label.slice(0,39)+'…':label}</text>
            </g>;
          })}
        </g>}
      </svg>
    </div>
    <div className="dg-bar">
      <select aria-label="Элемент схемы" value={node?'n'+node.id:edge?'e'+selection:''} onChange={e=>{
        const s=e.target.value;select(!s?null:s[0]==='n'?s.slice(1):Number(s.slice(1)));
      }}>
        <option value="">Узлы · {nodes.length}　Связи · {graph.edges.length}</option>
        {nodes.map(n=><option key={n.id} value={'n'+n.id}>{n.label}</option>)}
        {graph.edges.map((e,i)=><option key={i} value={'e'+i}>{map.get(e.from).label} → {map.get(e.to).label}</option>)}
      </select>
      {onChange&&node&&nodes.length>1&&graph.edges.length<80&&<select aria-label="Добавить связь" value="" onChange={e=>{
        if(!e.target.value)return;
        change({...current,edges:[...graph.edges,{from:node.id,to:e.target.value,label:''}]});select(graph.edges.length);
      }}><option value="">Связать с…</option>{choices(node.id)}</select>}
    </div>
    {onChange&&(node||edge)&&<div className="dg-bar">
      <input aria-label="Подпись элемента" key={String(selection)+':'+(node?'n':'e')} defaultValue={(node||edge).label}
        placeholder="Подпись связи" maxLength={node?60:40} onChange={e=>{
          const label=e.target.value.trim();
          if((label||edge)&&label!==(node||edge).label)update({label});
        }} onBlur={e=>{e.target.value=(node||edge).label;}} onKeyDown={e=>{if(e.key==='Enter')e.target.blur();}}/>
      {node?<select aria-label="Тип узла" value={node.type} onChange={e=>update({type:e.target.value})}>
        {Object.entries(nodeTypes).map(([v,[s]])=><option key={v} value={v}>{s}</option>)}
      </select>:<>
        <select aria-label="Начало связи" value={edge.from} onChange={e=>update({from:e.target.value})}>{choices(edge.to)}</select>
        <select aria-label="Конец связи" value={edge.to} onChange={e=>update({to:e.target.value})}>{choices(edge.from)}</select>
      </>}
      <button type="button" title={node?'Удалить узел и его связи':'Удалить связь'} disabled={!!node&&nodes.length===1} onClick={remove}><Trash2 size={15}/></button>
    </div>}
    {edge?.evidence&&<small>Источник · {edge.evidence}</small>}
    {!onChange&&(node||edge)&&<small>{(node||edge).label}</small>}
    {onChange&&!node&&!edge&&<small>Перетащите узел или выберите элемент для правки.</small>}
  </section>;
}
