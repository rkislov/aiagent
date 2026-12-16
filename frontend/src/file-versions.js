const time = new Intl.DateTimeFormat('ru-RU',{day:'numeric', month:'short',year:'numeric',
  hour:'2-digit', minute:'2-digit',second:'2-digit'});

export function versionDetails(file) {
  return [file.created && time.format(file.created*1000),file.extension.toUpperCase(),
    file.size && (file.size < 1048576 ? Math.ceil(file.size/1024)+' КБ' : (file.size/1048576).toFixed(1)+' МБ')]
    .filter(Boolean).join(' · ');
}

export function versionPair(active, other) {
  // History is displayed newest first. Show an older revision on the left.
  return other.original === active.id || (active.original !== other.id && other.created > active.created)
    ? [active,other] : [other,active];
}

const folded = text => text.toLowerCase().normalize('NFC').replaceAll('ё','е');
export function filterDocuments(files, exclude, query, related) {
  const words = folded(query).trim().split(/\s+/);
  const versions=[], rest=[];
  for(const file of files) {
    if(file.id===exclude) continue;
    const label=folded(file.name);
    if(words.every(word=>label.includes(word))) (related.has(file.id)?versions:rest).push(file);
  }
  return [...versions,...rest];
}

export async function downloadWord(path, body, filename, signal) {
  const response = await fetch('/api'+path,{
    method:'POST', headers:{'Content-Type':'application/json'}, signal,
    body:JSON.stringify(body),
  });
  if(!response.ok) {
    const error=await response.json().catch(()=>({}));
    throw Error(typeof error.detail==='string' ? error.detail : 'Не удалось создать файл Word.');
  }
  const blob=await response.blob();
  if(!blob.type.includes('wordprocessingml')) throw Error('Не удалось получить Word.');
  if(signal.aborted)return;
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);
  link.download=filename;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),10000);
}
