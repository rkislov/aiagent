const collator = new Intl.Collator('ru', {numeric: true, sensitivity: 'base'});

export function directoryRows(users, groups, search, filter, sort) {
  const memberships = new Map();
  for (const group of groups || []) {
    for (const id of group.members) {
      if (!memberships.has(id)) memberships.set(id, []);
      memberships.get(id).push(group.name);
    }
  }

  const query = search.trim().toLowerCase();
  const selected = new Set(groups?.find(group => group.id === filter)?.members);
  const rows = users.filter(user => user.username.toLowerCase().includes(query) &&
    (filter === 'all' || filter === 'admins' && user.admin || filter === 'blocked' && user.disabled ||
      selected.has(user.id)))
    .map(user => ({...user, groups: (memberships.get(user.id) || []).join(' · ')}));

  const key = sort.key;
  const direction = sort.descending ? -1 : 1;
  return rows.sort((a, b) => {
    // Match the displayed Russian labels, e.g. Администратор before Пользователь.
    const delta = key === 'admin' || key === 'enrolled' ? b[key] - a[key]
      : key === 'disabled' || key === 'active_sessions' ? a[key] - b[key]
      : collator.compare(a[key], b[key]);
    return delta * direction || collator.compare(a.username, b.username);
  });
}
