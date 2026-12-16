export function parseTemplate(text) {
  const fields=new Map();
  const pattern=/\{\{([^{}\n]+)\}\}/g;
  const parts=[];
  let start=0;
  for(const match of text.matchAll(pattern)) {
    const [label,...rest]=match[1].split(':');
    const name=label.trim();
    const choices=rest.length?rest.join(':').split('|').map(v=>v.trim()):[];
    if(!name||choices.includes('')||fields.size>=40&&!fields.has(name)) throw Error('Проверьте названия и варианты. Допускается до 40 полей.');
    const previous=fields.get(name);
    if(previous&&choices.length&&previous.length&&JSON.stringify(previous)!==JSON.stringify(choices))
      throw Error('Варианты для поля «'+name+'» различаются.');
    if(!previous||choices.length)fields.set(name,choices);
    parts.push(text.slice(start,match.index),{name});
    start=match.index+match[0].length;
  }
  parts.push(text.slice(start));
  if(parts.some(v=>typeof v==='string' && (v.includes('{{')||v.includes('}}'))))throw Error('Закройте каждое поле двойными фигурными скобками.');
  return {fields:[...fields], render:values=>parts.map(v=>typeof v==='string'?v:(values.get(v.name)?.trim()||'«'+v.name+'»')).join('')};
}
