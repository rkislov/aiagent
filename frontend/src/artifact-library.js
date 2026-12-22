import {ARTIFACT_MAX, ARTIFACT_NAMES, detectArtifacts, stripOuterFence} from './artifact-content.js';

export function answerDocument(message) {
  if (!message?.messageId || message.role!=='assistant' || message.private ||
      !message.text?.trim() || message.text.length>ARTIFACT_MAX) return null;
  const title = message.text.trim().split('\n',1)[0].replace(/^#+\s*/, '').replace(/[*_`]/g,'').trim();
  return {key:'doc-'+message.messageId,message_id:message.messageId,title:title.slice(0,75)||'Ответ',
    kind:'markdown',content:message.text};
}

// Parsing happens once per finished answer, never on a partial stream or on every keystroke.
const parsed = new WeakMap();
function fromAnswer(message) {
  if (!parsed.has(message)) {
    let parts=detectArtifacts(message.text);
    // Some models return a bare document or chart even with a requested format.
    const kind=message.artifactKind;
    if(Object.hasOwn(ARTIFACT_NAMES,kind)&&!parts.some(part=>part.kind===kind)&&message.text.length<=ARTIFACT_MAX) {
      parts=[{kind,title:ARTIFACT_NAMES[kind],content:stripOuterFence(message.text)}];
    }
    const entries = parts.map((part,i)=>({
      ...part, block_index:i, message_id:message.messageId, key:message.messageId+'-'+i,
    }));
    parsed.set(message,entries);
  }
  return parsed.get(message);
}

export function artifactIndex(messages, saved) {
  const sources = [];
  const compact = new Set();
  const edited = new Set(saved.filter(row=>row.block_index!=null).map(row=>row.message_id+'-'+row.block_index));
  for (let i=messages.length-1;i>=0;i--) {
    const m=messages[i];
    if (m.role!=='assistant'||m.private||m.loading||!m.messageId||!m.text) continue;
    const entries=fromAnswer(m);
    sources.push(...entries.filter(row=>!edited.has(row.key)));
    if (entries.length===1 && entries[0].kind!=='code' && stripOuterFence(m.text)!==m.text)
      compact.add(m.messageId);
  }
  const items=[...saved.map(row=>({...row,key:row.id})),...sources];
  const byMessage=new Map();
  for(const item of items) {
    const id=item.message_id;
    if(!byMessage.has(id))byMessage.set(id,[]);
    byMessage.get(id).push(item);
  }
  // Show diagrams before incidental Markdown tables, preserving persisted source indices.
  for(const rows of byMessage.values())
    rows.sort((a,b)=>Number(b.kind==='diagram')-Number(a.kind==='diagram'));
  return {items,byMessage,compact};
}

export const sourceMarker='\n\nИсходник артефакта для редактирования\n';
export function artifactTask(request,content) {
  return 'Измени артефакт. '+request.trim()+sourceMarker+content;
}

export function sourceFileName(title,kind) {
  // HTML and program text always download as inert source.
  const ext = ({markdown:'md',presentation:'md',chart:'json',diagram:'json'})[kind]||'txt';
  const base = title.replace(/[\\/:*?"<>|\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g,' ').trim();
  return (base||'artifact')+'.'+ext;
}
