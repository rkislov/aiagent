import {requestedDeck} from './private-deck.js';
import profiles from '../../superagent/web/static/presentation-profiles.json' with {type:'json'};

export {profiles};

const marker = profile => 'Сценарий презентации — ' + profile.label + '.';

export function presentationBrief(task) {
  const profile = profiles.find(p => task.startsWith(marker(p) + '\n'));
  return profile ? task.slice(marker(profile).length + 1) : task;
}

export function profileFor(task) {
  const text = task.trim().split('\n\nПрикреплённые файлы', 1)[0];
  const normalized = text.toLowerCase().replaceAll('ё', 'е');
  return profiles.find(p => text.startsWith(marker(p)))
    ?? profiles.find(p => new RegExp(p.pattern).test(normalized))
    ?? profiles[0];
}

export function isPresentationTask(task) {
  try { return Boolean(requestedDeck(task)); }
  catch { return true; } // The submit path explains an invalid slide count.
}

export function presentationTask(task, profileId) {
  const profile = profiles.find(p => p.id === profileId);
  if (!profile || task.startsWith(marker(profile))) return task;
  task = presentationBrief(task);
  const prompt = isPresentationTask(task) ? task.trim()
    : 'Собери презентацию PowerPoint.' + (task.trim() ? '\n' + task.trim() : '');
  return marker(profile) + '\n' + prompt;
}
