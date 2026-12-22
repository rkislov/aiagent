// Treat all model output as data. No HTML, URLs, scripts or externally loaded shapes.
export const nodeTypes={
  person:['Роль','#8b55b9'],client:['Клиент','#376ccb'],service:['Сервис','#5d50c5'],
  artifact:['Артефакт','#18728b'],store:['Данные','#087d75'],external:['Внешняя система','#a15a17'],decision:['Условие','#b54570'],
};
export const width=196,height=86;

function text(value,limit,field) {
  if(typeof value!=='string'||value.trim().length>limit||/[\u0000-\u001f]/.test(value))
    throw Error(field+' — текст до '+limit+' символов.');
  return value.trim();
}
export function parseDiagram(source){
  let raw;
  try {raw=JSON.parse(source);} catch {throw Error('Проверьте JSON схемы в режиме «Изменить».');}
  if(!Array.isArray(raw?.nodes)||!raw.nodes.length||raw.nodes.length>40||
    !Array.isArray(raw.edges)||raw.edges.length>80) throw Error('Нужны nodes (1–40 узлов) и edges (до 80 связей).');
  const ids=new Set();
  const nodes=raw.nodes.map(n=>{
    const id=n?.id;
    if(typeof id!=='string'||!/^[\w-]{1,64}$/.test(id)||ids.has(id))throw Error('Укажите уникальные ID узлов из латиницы, цифр, «-» и «_».');
    ids.add(id);
    const type=n.type??'service', label=text(n.label,60,'Название узла');
    if(!label||typeof type!=='string'||!Object.hasOwn(nodeTypes,type))throw Error('Проверьте название и тип узла '+id+'.');
    const node={id,label,type};
    if(n.x!==undefined||n.y!==undefined){
      if(![n.x,n.y].every(v=>Number.isFinite(v)&&v>=0&&v<=6000))throw Error('Координаты узла должны быть от 0 до 6000.');
      Object.assign(node,{x:n.x,y:n.y});
    }
    return node;
  });
  const edges=raw.edges.map((e,i)=>{
    if(!ids.has(e?.from)||!ids.has(e?.to)||e.from===e.to)throw Error('Связь '+(i+1)+' должна соединять два разных узла схемы.');
    const edge={from:e.from,to:e.to,label:text(e.label??'',40,'Подпись связи')};
    if(e.evidence)edge.evidence=text(e.evidence,240,'Источник связи');
    return edge;
  });
  return {title:text(raw.title??'',120,'Заголовок'),nodes,edges};
}

// Layer roots first, breaking cycles deterministically in document order.
export function layout(graph,reset=false){
  const remaining=new Set(graph.nodes.map(n=>n.id)), layers=[];
  while(remaining.size){
    const waiting=new Set(graph.edges.filter(e=>remaining.has(e.from)).map(e=>e.to));
    const level=[...remaining].filter(id=>!waiting.has(id));
    if(!level.length)level.push(remaining.values().next().value);
    for(const id of level)remaining.delete(id);
    for(let i=0;i<level.length;i+=5)layers.push(level.slice(i,i+5));
  }
  const span=Math.max(...layers.map(l=>l.length));
  return {...graph,nodes:graph.nodes.map(n=>{
    if(!reset&&n.x!==undefined)return n;
    const row=layers.findIndex(l=>l.includes(n.id)), layer=layers[row];
    return {...n,x:22+((span-layer.length)/2+layer.indexOf(n.id))*252,y:18+row*148};
  })};
}
// Keep parallel and return paths distinct, including on exported SVGs.
export function edgeLanes(edges){
  const groups=new Map(), lanes=[];
  edges.forEach(({from,to},i)=>{
    const pair=[from,to].sort().join(':');
    if(!groups.has(pair))groups.set(pair,[]);
    groups.get(pair).push(i);
  });
  for(const group of groups.values()){
    const step=Math.min(.29,.76/Math.max(1,group.length-1));
    group.forEach((i,j)=>{lanes[i]=(j-(group.length-1)/2)*step;});
  }
  return lanes;
}

function escapeXML(v){
  return v.replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;').replaceAll('>','&gt;');
}
export function drawio(graph){
  const cells=graph.nodes.map(n=>'<mxCell id="n-'+n.id+'" value="'+escapeXML(n.label)+'" style="rounded=1;whiteSpace=wrap;html=0;fillColor=#ffffff;strokeWidth=2;strokeColor='+nodeTypes[n.type][1]+';" vertex="1" parent="1"><mxGeometry x="'+n.x+'" y="'+n.y+'" width="'+width+'" height="'+height+'" as="geometry"/></mxCell>');
  graph.edges.forEach((e,i)=>cells.push('<mxCell id="e-'+i+'" edge="1" parent="1" source="n-'+e.from+'" target="n-'+e.to+'" value="'+escapeXML(e.label)+'" style="html=0;edgeStyle=orthogonalEdgeStyle;endArrow=block;"><mxGeometry relative="1" as="geometry"/></mxCell>'));
  return '<mxfile><diagram name="'+escapeXML(graph.title||'Схема')+'"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'+cells.join('')+'</root></mxGraphModel></diagram></mxfile>';
}
export function mermaid(graph){
  // Prefix and number identifiers so keywords and user-provided IDs cannot become directives.
  const quoted=s=>'"'+s.replace(/[^\p{L}\p{N} _.,:-]/gu,c=>'#'+c.codePointAt(0)+';')+'"';
  const ref=id=>'n'+graph.nodes.findIndex(n=>n.id===id);
  return ['flowchart TD',...graph.nodes.map(n=>'  '+ref(n.id)+'['+quoted(n.label)+']'),
    ...graph.edges.map(e=>'  '+ref(e.from)+' -->'+(e.label?'|'+quoted(e.label)+'|':'')+' '+ref(e.to))].join('\n');
}
