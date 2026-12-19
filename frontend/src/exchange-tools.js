// One set of labels for the skill library, progress indicator and approval cards.
const actions = {
  inbox: ['Входящие письма', 'Читаю входящие', 'прочитать входящие письма', 'mail'],
  message: ['Чтение письма', 'Читаю письмо', 'прочитать письмо', 'mail'],
  calendars: ['Список календарей', 'Смотрю календари', 'получить список календарей', 'calendar'],
  calendar: ['События календаря', 'Проверяю расписание', 'посмотреть события календаря', 'calendar'],
  contacts: ['Личные контакты', 'Читаю контакты', 'прочитать контакты', 'contacts'],
  create_draft: ['Черновик письма', 'Сохраняю черновик', 'сохранить черновик письма', 'mail'],
  create_event: ['Создание события', 'Добавляю событие в календарь', 'добавить событие в календарь', 'calendar'],
};

export const exchangeTools = Object.create(null);
for (const [source, provider] of [['exchange_server', 'Exchange Server'], ['exchange_online', 'Microsoft 365']]) {
  for (const [action, [title, phase, approval, kind]] of Object.entries(actions)) {
    exchangeTools[source + '_' + action] = {
      source, kind, write: action.startsWith('create_'), title: title + ' · ' + provider,
      phase: phase + ' · ' + provider, approval: approval + ' в ' + provider,
    };
  }
}

export function exchangeAvailability(name, sources) {
  const tool = exchangeTools[name];
  if (!tool) return '';
  const connection = sources?.find(item => item.id === tool.source);
  if (!connection?.enabled) return 'Подключение выключено';
  if (tool.write && !connection.tools?.includes(name)) return 'Включите запись в подключении';
  return tool.write ? 'Запись' : 'Чтение';
}

// Scope belongs to one pending request. Never add a grant that was not offered
// for the same provider, even if a poll replaces or removes part of the list.
export function exchangeAccounts(scope) {
  if (!Array.isArray(scope?.accounts)) return [];
  return scope.accounts.filter(account => Array.isArray(account?.actions)).map(account => ({
    ...account,
    actions: account.actions.filter(action => exchangeTools[action?.name] && exchangeTools[action.name].source === account.source),
  })).filter(account => account.actions.length);
}

export function exchangeSelection(accounts, selected) {
  return accounts.flatMap(account => account.actions
    .filter(action => selected ? selected.has(action.name) : action.selected === true)
    .map(action => action.name));
}

const guideTools = {
  'starter:exchange-mail': ['inbox', 'message'],
  'starter:exchange-calendar': ['calendar'],
  'starter:exchange-contacts': ['contacts'],
  'starter:exchange-draft': ['create_draft'],
  'starter:exchange-event': ['create_event'],
};

// Show a shortcut to the relevant setting, without enabling a source on behalf of the user.
export function exchangeHint(guides, {sources=[], selected, agentTools} = {}) {
  const required = guides.flatMap(g => Object.hasOwn(guideTools, g.name) ? guideTools[g.name] : []);
  if (!required.length) return '';
  const enabled = sources.filter(s => s.enabled && ['exchange_server','exchange_online'].includes(s.id));
  if (!enabled.length) return 'Подключите Exchange';
  const supports = (source, grants) => required.every(action => {
    const name = source.id + '_' + action;
    return source.tools.includes(name) && (!grants || grants.includes(name));
  });
  if (!enabled.some(s => supports(s))) return 'Разрешите запись в Microsoft 365';
  const allowed = enabled.filter(s => supports(s, agentTools));
  if (!allowed.length) return 'У агента нет нужных навыков Exchange';
  if (selected && !allowed.some(s => selected.includes(s.id))) return 'Включите Exchange в этом чате';
  return '';
}

// Preserve the explicitly supplied wall time and offset, even on a different device.
export function exchangeDate(value) {
  if (typeof value !== 'string') return '';
  const iso = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})(?::00)?(Z|[+-]\d{2}:\d{2})$/;
  return value.replace(iso, (_,year,month,day,time,zone) =>
    `${day}.${month}.${year} ${time} UTC${zone === 'Z' ? '' : zone}`);
}

export function exchangePreview(values) {
  const {service, account, server, to, cc, body, ...data} = values;
  if (data.start) data.start = exchangeDate(data.start);
  if (data.end) data.end = exchangeDate(data.end);
  if (data.calendar === '') data.calendar = 'Основной календарь';
  return Object.fromEntries(Object.entries({
    service, account, server,
    to: Array.isArray(to) ? to.join(', ') || 'Не указан' : to,
    cc: Array.isArray(cc) ? cc.join(', ') : cc,
    ...data, body,
  }).filter(([, value]) => value != null && value !== ''));
}
