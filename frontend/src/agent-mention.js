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

export function mentionAt(text, caret=text.length) {
  if (!Number.isInteger(caret) || caret<=0 || caret>text.length) return null;
  const start=text.lastIndexOf('@',caret-1);
  if (start<0 || (start>0 && !/\s/.test(text[start-1]))) return null;
  // A space ends the command so accepting an agent never consumes a task.
  const query=text.slice(start+1,caret);
  if (!/^[\p{L}\p{M}\p{N}_-]*$/u.test(query) || inCode(text.slice(0,start))) return null;
  return {start,end:caret,query};
}

export function removeMention(text, mention) {
  if (!mention || text.slice(mention.start,mention.end)!=='@'+mention.query) {
    return {text,caret:text.length};
  }
  let before=text.slice(0,mention.start), after=text.slice(mention.end);
  if (after.startsWith(' ')) after=after.slice(1);
  else if (before.endsWith(' ') && /^[.,!?;:]/.test(after)) before=before.slice(0,-1);
  return {text:before+after,caret:before.length};
}

const fold=value=>(value || '').normalize('NFC').toLowerCase().replaceAll('ё','е').replace(/[\s_-]+/g,' ').trim();

export function matchAgents(agents, query) {
  const term=fold(query);
  if (!term) return agents.slice();
  function rank(value) {
    const label=fold(value);
    if (label===term) return 0;
    if (label.startsWith(term)) return 1;
    if (label.includes(' '+term)) return 2;
    return label.includes(term) ? 3 : Infinity;
  }
  // Keep the workspace order for equally good matches.
  return agents.map(agent=>({agent,score:Math.min(rank(agent.display_name),rank(agent.name),rank(agent.alias))}))
    .filter(row=>Number.isFinite(row.score))
    .sort((a,b)=>a.score-b.score)
    .map(row=>row.agent);
}
