// Only inspect Markdown when there is a possible mention at the cursor.
function inCode(prefix) {
  if (!prefix.includes('`') && !prefix.includes('~~~')) return false;
  let fence='', span='';
  for (const line of prefix.split('\n')) {
    const marker=line.match(/^\s*(`{3,}|~{3,})/)?.[1];
    if (fence) {
      if (marker?.startsWith(fence) && line.trim()===marker) fence='';
    } else if (marker) {
      fence=marker;
      span='';
    } else {
      for (const [run] of line.matchAll(/\\.|`+/g)) {
        if (run[0]==='`') span=span===run ? '' : span || run;
      }
    }
  }
  return !!(fence || span);
}

function tokenAt(text, caret, trigger, pattern) {
  if (!Number.isInteger(caret) || caret<=0 || caret>text.length) return null;
  const start=text.lastIndexOf(trigger,caret-1);
  if (start<0 || (start>0 && !/\s/.test(text[start-1]))) return null;
  // A space ends the command so accepting a suggestion never consumes a task.
  const query=text.slice(start+1,caret);
  if (!pattern.test(query) || inCode(text.slice(0,start))) return null;
  return {start,end:caret,query};
}

export function mentionAt(text, caret=text.length) {
  return tokenAt(text,caret,'@',/^[\p{L}\p{M}\p{N}_-]*$/u);
}

export function guideAt(text, caret=text.length) {
  // Keep amounts, interpolation and the middle of an existing token literal.
  const token=tokenAt(text,caret,'$',/^(?:starter:)?(?:\p{L}[\p{L}\p{M}\p{N}_-]*)?$/iu);
  if (!token || /[\p{L}\p{N}_$({/-]/u.test(text[caret]||'')) return null;
  return {...token,trigger:'$'};
}

export function removeMention(text, mention) {
  if (!mention || text.slice(mention.start,mention.end)!==(mention.trigger||'@')+mention.query) {
    return {text,caret:text.length};
  }
  let before=text.slice(0,mention.start), after=text.slice(mention.end);
  if (after.startsWith(' ')) after=after.slice(1);
  else if (before.endsWith(' ') && /^[.,!?;:]/.test(after)) before=before.slice(0,-1);
  return {text:before+after,caret:before.length};
}

const fold=value=>(value || '').normalize('NFC').toLowerCase().replaceAll('ё','е').replace(/[\s_-]+/g,' ').trim();

function matches(items, query, fields) {
  const term=fold(query);
  if (!term) return items.slice();
  function rank(value) {
    const label=fold(value);
    if (label===term) return 0;
    if (label.startsWith(term)) return 1;
    if (label.includes(' '+term)) return 2;
    return label.includes(term) ? 3 : Infinity;
  }
  // Keep the workspace order for equally good matches.
  return items.map(item=>({item,score:Math.min(...fields(item).map(rank))}))
    .filter(row=>Number.isFinite(row.score))
    .sort((a,b)=>a.score-b.score)
    .map(row=>row.item);
}

export function matchAgents(agents, query) {
  return matches(agents,query,agent=>[agent.display_name,agent.name,agent.alias]);
}

export const maxGuides=3;

export function guideChoices(guides, query, selected) {
  if (selected.length>=maxGuides) {
    return {items:[],empty:'Выбрано три навыка. Чтобы добавить другой, уберите один над сообщением.'};
  }
  const found=matches(guides,query,guide=>[guide.title,guide.name,guide.name.replace(/^starter:/,'')]);
  const items=found.filter(guide=>!selected.includes(guide.name));
  const empty=!guides.length?'Пока нет доступных навыков.':found.length
    ? 'Эти навыки уже добавлены.' : 'Навык не найден. Попробуйте другое название.';
  return {items,empty};
}
