// Mirrors supports_autoroute for connections whose lists contain non-chat models.
const nonChat = /(?:^|[/.:_-])(?:embed\w*|bge|rerank\w*|whisper|tts|transcribe|moderation|realtime|audio|speech|image|dall-e|flux|stable-diffusion)(?:$|[/.:_-])/i;
export function routingModels(chatModels) {
  return [...new Set(chatModels)].filter(id => id.trim() && id.trim() === id && !/[\x00-\x1f]/.test(id) && !nonChat.test(id));
}

export function keylessEndpoint(entry) {
  if (entry.type !== 'openai' || entry.api_key || entry.api_key_present) return false;
  try {
    return !['api.openai.com', 'api.deepseek.com'].includes(new URL(entry.base_url).hostname);
  } catch {
    return false;
  }
}

// Keep overrides tied to the exact endpoint and model, even while editing the form.
export function changeProvider(entry, key, value) {
  const next = {...entry, [key]: value};
  if (value === entry[key]) return next;
  if (key === 'type' || key === 'base_url') {
    return {...next, privacy_model: null, privacy_server: false, verify_tls: true, routing: {}};
  }
  if (key === 'models' && entry.routing) {
    const models = new Set(value);
    next.routing = Object.fromEntries(Object.entries(entry.routing).filter(([id]) => models.has(id)));
  }
  if (key === 'verify_tls' && entry.routing) {
    next.routing = Object.fromEntries(Object.entries(entry.routing).map(([id, rule]) => [id, {...rule, trusted: false}]));
  }
  return next;
}

function number(value) {
  if (typeof value === 'number') return value;
  const text = value?.trim().replace(',', '.');
  if (!text) return null;
  return /^(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text) ? Number(text) : NaN;
}

// Keep uncommitted decimals, including a trailing comma, intact until saving.
export function parseRule(rule) {
  const input_usd = number(rule.input_usd);
  const output_usd = number(rule.output_usd);
  const speed_ms = number(rule.speed_ms);
  if ([input_usd, output_usd].some(n => n !== null && (!Number.isFinite(n) || n < 0 || n > 1e9))) {
    return {error: 'Укажите цену от 0 до 1 000 000 000 USD.'};
  }
  if ((input_usd == null) !== (output_usd == null)) {
    return {error: 'Заполните обе цены или оставьте оба поля пустыми.'};
  }
  if (speed_ms !== null && (!Number.isInteger(speed_ms) || speed_ms < 1 || speed_ms > 3600000)) {
    return {error: 'Время ответа должно быть целым числом от 1 до 3 600 000 мс.'};
  }
  return {value: {...rule, input_usd, output_usd, speed_ms}};
}

export function providersForSave(providers) {
  return Object.fromEntries(Object.entries(providers).map(([name, entry]) => {
    const routing = Object.fromEntries(Object.entries(entry.routing || {}).map(([id, rule]) => {
      const {error, value} = parseRule(rule);
      if (error) throw Error(`Автовыбор · ${name} / ${id}. ${error}`);
      return [id, value];
    }));
    return [name, {...entry, routing}];
  }));
}
