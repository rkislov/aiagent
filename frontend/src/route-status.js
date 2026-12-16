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
