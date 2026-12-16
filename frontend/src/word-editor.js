// DOCX offsets are Unicode code points. A DOM Range uses UTF-16 offsets,
// so always count the actual text prefix rather than range.startOffset.
export const paragraphLimit = 20000;
export const editLimit = 500000;
export const size = text => Array.from(text).length;

export function selectionAt(paragraph, range) {
  const prefix=range.cloneRange();
  prefix.selectNodeContents(paragraph);
  prefix.setEnd(range.startContainer,range.startOffset);
  return size(prefix.toString());
}

export function previewText(source, edit) {
  if(!edit)return source;
  const chars=Array.from(source);
  return chars.slice(0,edit.start).join('')+edit.new+chars.slice(edit.start+size(edit.old)).join('');
}

// Each staged paragraph has one exact span in the immutable source. If a
// second selection intersects a previous edit, merge the spans in *display*
// coordinates, then map their extent back to the original paragraph.
export function replacement(previous, {path,source,start,text}, value) {
  const visible=Array.from(previewText(source,previous));
  const end=start+size(text);
  if(!path||!Number.isInteger(start)||start<0||visible.slice(start,end).join('')!==text) {
    throw Error('Выделение изменилось. Выберите текст ещё раз.');
  }
  if(visible.length+size(value)-size(text)>paragraphLimit) {
    throw Error('Сократите абзац до 20 000 символов.');
  }
  if(!previous)return {path,start,old:text,new:value};
  const from=Math.min(start,previous.start);
  const to=Math.max(end,previous.start+size(previous.new));
  const old=Array.from(source).slice(from,to+size(previous.old)-size(previous.new)).join('');
  const next=visible.slice(from,start).join('')+value+visible.slice(end,to).join('');
  return {path,start:from,old,new:next};
}

export const initialDraft = {edits:new Map(),undo:[],redo:[]};

function write(edits, path, item) {
  const next=new Map(edits);
  if(item)next.set(path,item);
  else next.delete(path);
  return next;
}

export function draftReducer(state, action) {
  const {edits,undo,redo}=state;
  if(action.type==='edit'){
    const {edit}=action;
    const {path}=edit;
    const step={path,previous:edits.get(path),next:edit.old===edit.new?undefined:edit};
    return {edits:write(edits,path,step.next),undo:[...undo.slice(-99),step],redo:[]};
  }
  if(action.type==='undo' && undo.length){
    const step=undo.at(-1);
    return {edits:write(edits,step.path,step.previous),undo:undo.slice(0,-1),redo:[...redo,step]};
  }
  if(action.type==='redo' && redo.length){
    const step=redo.at(-1);
    return {edits:write(edits,step.path,step.next),undo:[...undo,step],redo:redo.slice(0,-1)};
  }
  if(action.type==='reset')return initialDraft;
  return state;
}

export function rewritePrompt(selection, instruction) {
  return 'Предложи замену фрагмента ' + JSON.stringify(selection.trim()) + '.\n' + instruction.trim();
}

// A generated Word paragraph can begin with a real indentation tab. Keep it
// outside the model's rewrite, as well as spaces at the edges of a selection.
export function insertSuggestion(source, suggestion) {
  return source.match(/^\s*/u)[0]+suggestion.trim().replace(/\r\n?/g,'\n')+source.match(/\s*$/u)[0];
}
