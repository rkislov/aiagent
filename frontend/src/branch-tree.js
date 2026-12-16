export function branchKey(id, agent) {
  return (agent || '') + ':' + id;
}

// The API returns flat rows, newest siblings first. Walk them iteratively so
// deeply nested branches never blow the call stack. Keep ancestors on search.
export function branchRows(nodes, query = '') {
  const groups = new Map();
  for (const node of nodes) {
    const parent = node.parent ? branchKey(node.parent, node.parent_agent) : '';
    if (!groups.has(parent)) groups.set(parent, []);
    groups.get(parent).push({...node, key:branchKey(node.id, node.agent), parentKey:parent});
  }
  const pending = [], ordered = [];
  function enqueue(parent, depth) {
    const group = groups.get(parent) || [];
    for (let i=group.length-1;i>=0;i--) pending.push({...group[i], depth});
  }
  enqueue('', 0);
  while (pending.length) {
    const node = pending.pop();
    ordered.push(node);
    enqueue(node.key, node.depth + 1);
  }
  const clean = text => text.trim().toLowerCase().replaceAll('ё', 'е');
  const term = clean(query);
  if (!term) return ordered;
  const keep = new Set();
  for (let i=ordered.length-1;i>=0;i--) {
    const node = ordered[i];
    if (keep.has(node.key) || clean(node.title).includes(term)) {
      keep.add(node.key);
      keep.add(node.parentKey);
    }
  }
  return ordered.filter(row => keep.has(row.key));
}
