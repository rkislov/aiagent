// Only the open conversation can run automatically. No storage or replay on reload.
export const emptyQueue = {items: [], paused: false, edit: null};

export function updateQueues(queues, {key, type, id, text, routing}) {
  if (type === 'pause') {
    return Object.fromEntries(Object.entries(queues).map(([k,q])=>[k,{...q,paused:true}]));
  }
  if (!key) return queues;
  const current = queues[key] || emptyQueue;
  const next = {...current};
  switch (type) {
    case 'add':
      if (!text.trim() || text.trim().length > 100000) return queues;
      next.items = [...current.items, {id, text:text.trim(), ...(routing ? {routing} : {})}];
      break;
    case 'edit':
      next.edit = current.items.find(item=>item.id===id) || null;
      break;
    case 'draft':
      if (!current.edit) return queues;
      next.edit = {...current.edit, text};
      break;
    case 'save':
      if (!current.edit?.text.trim() || current.edit.text.trim().length > 100000) return queues;
      next.items = current.items.map(item=>item.id===current.edit.id ? {...item,text:current.edit.text.trim()} : item);
      next.edit = null;
      break;
    case 'remove':
      next.items = current.items.filter(item=>item.id!==id);
      if (current.edit?.id===id) next.edit = null;
      break;
    case 'resume':
      next.paused = false;
      break;
    default: return queues;
  }
  const result = {...queues, [key]:next};
  if (!next.items.length) delete result[key];
  return result;
}

export function nextMessage(queue) {
  return !queue.paused && !queue.edit ? queue.items[0] : null;
}
