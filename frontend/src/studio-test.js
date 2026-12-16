export const examples = {
  'Сводка': 'Кратко подведи итоги встречи. Команда согласовала макет. Ирина пришлёт смету в пятницу, дату запуска пока не выбрали.',
  'Договор': 'Найди риск в условии договора и предложи правку. «Поставщик может изменить цену в любой момент без уведомления покупателя».',
  'Письмо': 'Подготовь вежливый ответ на письмо. «Добрый день! Можно перенести встречу на четверг, 11:00?»',
  'Документ': 'Создай документ Word с итогами встречи. Согласовали первый этап, бюджет обсудим в пятницу.',
};

export function defaultExample(draft) {
  const name = [draft.template_id, draft.name, draft.title].join(' ');
  return /lawyer|contract|юрист|договор/i.test(name) ? 'Договор' : /mail|почт/i.test(name) ? 'Письмо' : 'Сводка';
}

function amount(value) {
  const decimal = String(value).trim().replace(',', '.');
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(decimal)) return null;
  const n = Number(decimal);
  return Number.isFinite(n) && n <= 1e9 ? n : null;
}

export function asRate(fields) {
  if (!fields || !['USD','RUB','EUR'].includes(fields.currency)) return null;
  const input = amount(fields.input), output = amount(fields.output);
  return input === null || output === null ? null : {input, output, currency:fields.currency};
}

export function price(usage, rate) {
  if (!usage || !rate) return null;
  const {input_tokens:i, output_tokens:o, total_tokens:total} = usage;
  if (i == null || o == null) return rate.input===rate.output ? total * rate.input / 1e6 : null;
  return (i * rate.input + o * rate.output) / 1e6;
}

export function costText(usage, rate) {
  return amountText(price(usage,rate),rate?.currency);
}

export function amountText(n,currency) {
  if (n == null) return '—';
  const unit = {USD:'$', RUB:'₽', EUR:'€'}[currency];
  return (n>0 && n<0.000001 ? '< 0,000001' : n.toLocaleString('ru-RU',{maximumFractionDigits:6}))+' '+unit;
}

export function validateTest({agent,message}, models) {
  if (!agent.instructions.trim()) return 'Напишите инструкции агента в форме.';
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(agent.name)) return 'Проверьте имя агента в форме.';
  if (!models.includes(agent.model)) return 'Выберите модель из списка подключений.';
  if (!Number.isInteger(agent.max_steps) || agent.max_steps<1 || agent.max_steps>100)
    return 'Укажите лимит от 1 до 100 шагов.';
  if (!message.trim()) return 'Введите задание или выберите пример.';
  return '';
}

export function trialRequest(api) {
  const request_id = Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  return {
    request_id,
    abort: new AbortController(),
    stop: ()=>api('/studio/run/'+request_id+'/cancel',{method:'POST',body:'{}',keepalive:true}),
  };
}
