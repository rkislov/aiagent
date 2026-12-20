import {effortLabels} from './reasoning.js';

// Use the original server decision, never the current composer selection.
export function routeEffort(route) {
  if (!route?.effort_mode) return null; // older conversations
  const mode = {auto:'Авто', manual:'Вручную', fixed:'Фиксированный', default:'По умолчанию', unsupported:'Недоступно'};
  if (!Object.hasOwn(mode,route.effort_mode)) return null;
  const level = Object.hasOwn(effortLabels,route.effort) && route.effort!=='auto'
    ? effortLabels[route.effort][0] : null;
  return {
    label:level || (route.effort_mode==='unsupported' ? 'Без настройки' : 'По умолчанию'),
    mode:level ? mode[route.effort_mode] : null,
  };
}

// Receipts are cumulative. A replayed snapshot must not replace the active model
// with an earlier one, or turn the text of a tool event into routing metadata.
export function routeSwitches(route) {
  if (!Array.isArray(route?.switches)) return [];
  return route.switches.flatMap(change => {
    if (![change?.from, change?.to, change?.reason].every(value => typeof value === 'string' && value.trim())) return [];
    return [{from:change.from, to:change.to, reason:change.reason}];
  });
}

export function routeFromEvent(previous, event) {
  if (!['session','model_switch','snapshot','done','error'].includes(event.type)) return previous;
  const next = event.routing;
  if (typeof next?.model !== 'string' || !next.model) return previous;
  return routeSwitches(next).length < routeSwitches(previous).length ? previous : next;
}

export function routeTitle(policy) {
  const privacy = policy.trusted_only ? ' · только доверенные модели' : '';
  return 'Автовыбор' + privacy + (policy.failover === false ? ' · без переключения' : ' · с заменой при сбое');
}
