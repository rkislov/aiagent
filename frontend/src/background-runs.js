import {mailProgressText,phaseLabel} from './chat-activity.js';
import {artifactUrl} from './chat-artifacts.js';

// Keep the foreground turn in the chat's own activity line. A request that
// needs an answer takes priority even when a newer request is running.
export function backgroundRows(rows, busy, currentSession) {
  const rank = row => row.done ? 2 : row.phase === 'waiting' ? 0 : 1;
  return rows.filter(row => !busy || row.id !== currentSession)
    .sort((a,b) => rank(a)-rank(b) || (b.finished ?? b.started)-(a.finished ?? a.started));
}

export function runStatus(row) {
  if (!row.done) {
    if (row.phase === 'queued') return ['queued','В очереди'];
    if (row.phase === 'waiting') return ['waiting','Жду подтверждения'];
    return ['running', mailProgressText(row)||phaseLabel(row.phase)];
  }
  switch (row.outcome) {
    case 'done': return ['ready','Готово'];
    case 'cancelled': return ['cancelled','Остановлено'];
    case 'interrupted': return ['interrupted','Выполнение прервано'];
    case 'partial': return ['partial','Частично готово'];
    case 'error': return ['error','Ошибка выполнения'];
    default: return ['interrupted','Проверьте результат'];
  }
}

export function runDuration(started, finished) {
  if (!Number.isFinite(started) || !Number.isFinite(finished)) return '';
  const seconds = Math.max(0, Math.floor((finished-started)/1000));
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60];
  if (seconds >= 3600) parts.unshift(Math.floor(seconds / 3600));
  return parts.map((value,i) => i ? String(value).padStart(2,'0') : value).join(':');
}

export function runFiles(row) {
  // Only link to files served by our application. Never trust an arbitrary
  // URL provided in the output of a tool.
  const files = new Map();
  for (const file of row.files || []) {
    const url = artifactUrl(file);
    if (url) files.set(file.id,{id:file.id, name:file.name, url});
  }
  if (row.done && row.word_report && Number.isSafeInteger(row.answer) && row.answer>0 &&
      typeof row.id==='string' && /^[a-zA-Z0-9_-]{1,80}$/.test(row.id)) {
    const root = row.scope === 'conversation' ? '/api/conversations/' :
      row.scope === 'agent' && row.agent && /^[\w-]+$/.test(row.agent) ? '/api/sessions/'+row.agent+'/' : null;
    if (root) files.set('report',{id:'report', name:'Ответ в Word', url:root+row.id+'/messages/'+row.answer+'/word'});
  }
  return Array.from(files.values());
}
