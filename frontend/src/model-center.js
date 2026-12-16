export const modeLabels = {
  normal: 'Обычный', masked: 'С обезличиванием', local: 'Только локально',
};

export function modelHealth(row, now = Date.now()) {
  if (Date.parse(row.paused_until) > now) return 'paused';
  if (!row.enabled) return 'manual';
  if (!row.attempts) return 'idle';
  return row.errors ? 'warning' : 'healthy';
}

const totals = () => ({attempts:0, errors:0, total_tokens:0, usage_samples:0, cost_usd:0, cost_samples:0});
function add(total, row) {
  for (const key of Object.keys(total)) total[key] += row[key] ?? 0;
}

export function overview(models) {
  const summary = totals();
  const days = new Map();
  for (const model of models) {
    add(summary, model);
    for (const row of model.history || []) {
      if (!days.has(row.day)) days.set(row.day, totals());
      add(days.get(row.day), row);
    }
  }
  return {...summary, history:[...days.keys()].sort().map(day => ({day, ...days.get(day)}))};
}

// Preview only. The server applies all matching policies, including group membership.
export function allowedModels(models, rules) {
  return models.filter(row => rules.every(rule =>
    (rule.models == null || rule.models.includes(row.model)) &&
    (rule.mode === 'normal' || (row.enabled && row.trusted && (rule.mode === 'masked' || row.local)))));
}

export function parseDollars(value) {
  const amount = String(value).trim().replace(',', '.');
  return /^\d+(?:\.\d{1,6})?$/.test(amount) && Number(amount) <= 1_000_000 ? Number(amount) : null;
}
