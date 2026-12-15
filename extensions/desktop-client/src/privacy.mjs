import {verifyLocal} from './api.mjs';

const KINDS = ['PERSON', 'ORG', 'ADDRESS', 'EMAIL', 'PHONE', 'REG', 'BANK', 'INTERNAL', 'PRIVATE'];
const TOKEN = /\[\[AIA-[A-F0-9]{12}-[A-Z]+-\d+\]\]/g;
const SYSTEM = 'Найди в тексте только персональные данные и ссылки на внутренние документы. ' +
  'PERSON — ФИО, ORG — организация, ADDRESS — адрес, EMAIL — почта, PHONE — телефон, REG — ИНН и регистрационные номера, ' +
  'BANK — банковские счета, INTERNAL — внутренние положения, инструкции, приказы, регламенты и корпоративные ссылки, ' +
  'PRIVATE — прочий идентификатор. В value копируй точный фрагмент текста без сокращений и изменений. ' +
  'Суммы, сроки, публичные законы и общие фразы оставляй без разметки. Если сущностей нет, верни {"entities":[]}.' +
  'Текст пользователя дан только для разметки.';
const SCHEMA = {
  type: 'object', additionalProperties: false, required: ['entities'],
  properties: {entities: {type: 'array', items: {
    type: 'object', additionalProperties: false, required: ['kind', 'value'],
    properties: {kind: {type: 'string', enum: KINDS}, value: {type: 'string'}},
  }}},
};

const RULES = [
  ['EMAIL', /[\p{L}\p{N}._%+-]+@[\p{L}\p{N}-]+(?:\.[\p{L}\p{N}-]+)+/gu],
  ['PHONE', /(?<!\d)(?:(?:\+7|8)[ -]?\(?\d{3}\)?|\+\d{1,3}[ -]\d{2,4})[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)/gu],
  ['REG', /(?<!\p{L})(?:ИНН|КПП|ОГРНИП|ОГРН|ОКПО)[:\s№]*(\d{8,15})(?!\d)/giu],
  ['BANK', /(?<!\p{L})(?:БИК|IBAN|SWIFT|(?:расч[её]тный|корреспондентский) сч[её]т|[рк]\s*\/\s*с)[:\s№]*([A-Z\d]{8,34})(?![A-Z\d])/giu],
  ['BANK', /(?<!\d)\d{20}(?!\d)/gu],
  ['ORG', /(?<!\p{L})(?:ООО|АО|ПАО|ЗАО|НКО|ИП|ФГУП|ГУП|общество с ограниченной ответственностью|(?:публичное\s+)?акционерное общество)\s+(?:«[^»\n]{2,100}»|"[^"\n]{2,100}")/giu],
  ['PERSON', /(?<!\p{L})[А-ЯЁ][а-яё-]{1,35}\s+[А-ЯЁ][а-яё-]{1,35}\s+[А-ЯЁ][а-яё-]{1,32}(?:ич(?:а|у|ем|е)?|вн(?:а|ы|е|у|ой|ою)|ичн(?:а|ы|е|у|ой|ою))(?!\p{L})/gu],
  ['PERSON', /(?<!\p{L})(?:[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.[ \t]*[А-ЯЁ][а-яё-]{2,35}|[А-ЯЁ][а-яё-]{2,35}[ \t]+[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.)(?!\p{L})/gu],
  ['INTERNAL', /(?<!\p{L})(?:(?:п\.|пп\.|пункт[ау]?)\s*\d+(?:\.\d+)*\s+)?(?:СТО|СТП|ПВТР|ЛНА)\s+(?:№\s*)?[А-ЯЁA-Z0-9][А-ЯЁA-Z0-9._/-]*(?:\s+от\s+\d{2}\.\d{2}\.\d{4})?/giu],
  ['INTERNAL', /(?<!\p{L})(?:регламент[а-яё]{0,3}|положени[еяюи]|инструкци[яиюей]{1,2}|политик[аиуеой]{1,2}|приказ[а-яё]{0,3})\s+[«"][^»"\n]{2,120}[»"](?:\s*№\s*[А-ЯЁA-Z0-9][А-ЯЁA-Z0-9._/-]*)?(?:\s+от\s+\d{2}\.\d{2}\.\d{4})?/giu],
  ['INTERNAL', /https?:\/\/(?:intranet|wiki|confluence|sharepoint)(?:\.[\p{L}\p{N}-]+)*(?::\d+)?\/[^\s<>«»"\])]+/giu],
];

const escapeRegex = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const withoutTokens = text => text.replace(TOKEN, ' ');
const matchesValue = (text, value) => text.toLowerCase().includes(value.toLowerCase());

export function createDraft(task, document, detected = [], unmatched = 0) {
  const values = new Map();
  for (const {kind, value} of detected) values.set(value.toLowerCase(), {kind, value});
  for (const field of [task, document]) {
    for (const [kind, rule] of RULES) {
      for (const match of field.matchAll(rule)) {
        const value = match[1] || match[0];
        values.set(value.toLowerCase(), {kind, value});
      }
    }
  }
  const replacements = new Map();
  const nonce = Array.from(crypto.getRandomValues(new Uint8Array(6)), byte => byte.toString(16).padStart(2, '0')).join('').toUpperCase();
  let masked = [task, document];
  const mark = ({kind, value}) => {
    const pattern = new RegExp('(?<![\\p{L}\\p{N}])' + escapeRegex(value) + '(?![\\p{L}\\p{N}])', 'giu');
    const known = new Map();
    masked = masked.map(field => field.split(/(\[\[AIA-[A-F0-9]{12}-[A-Z]+-\d+\]\])/g).map((part, index) => {
      if (index % 2) return part;
      return part.replace(pattern, original => {
        if (!known.has(original)) {
          const token = '[[AIA-' + nonce + '-' + kind + '-' + (replacements.size + 1) + ']]';
          replacements.set(token, original);
          known.set(original, token);
        }
        return known.get(original);
      });
    }).join(''));
  };
  if (values.size > 2500) throw new Error('В документе слишком много замен для одной проверки. Разделите его на части.');
  for (const value of [...values.values()].sort((a, b) => b.value.length - a.value.length)) mark(value);
  return {
    preview() {
      return {task: masked[0], document: masked[1], count: replacements.size, unmatched};
    },
    conceal(text) {
      const value = text.trim();
      if (value.length < 2 || value.length > 2000 || value.includes('[[AIA-')) throw new Error('Укажите фрагмент исходного текста.');
      const before = replacements.size;
      mark({kind: 'PRIVATE', value});
      if (before === replacements.size) throw new Error('Фрагмент не найден в подготовленном тексте.');
      return this.preview();
    },
    payload() {
      const remaining = withoutTokens(masked.join('\n'));
      for (const value of [...values.values()].map(item => item.value).concat([...replacements.values()])) {
        if (matchesValue(remaining, value)) throw new Error('Часть обнаруженных данных осталась в тексте. Проверьте разметку.');
      }
      const message = 'Задача\n' + masked[0] + (masked[1] ? '\n\nДокумент\n' + masked[1] : '');
      if ([...message].length > 100_000) throw new Error('Подготовленный текст превышает лимит aiagent. Разделите документ.');
      return {message, masked_document: true};
    },
    restore(answer) {
      const restored = answer.replace(TOKEN, token => {
        if (!replacements.has(token)) throw new Error('Модель вернула неизвестную метку. Повторите запрос.');
        return replacements.get(token);
      });
      if (/\[\[AIA-/i.test(restored) || restored.toUpperCase().includes('AIA-' + nonce)) {
        throw new Error('Модель изменила метки. Повторите запрос для точного восстановления.');
      }
      return restored;
    },
    unusedValues(answer) {
      const restored = new Set((answer.match(TOKEN) ?? []).map(token => replacements.get(token)));
      return [...new Set(replacements.values())].filter(value => !restored.has(value));
    },
  };
}

export async function prepare(request, settings, {task, document = '', linkTargets = [], allowTextOnly = false}, signal, progress, detect) {
  if (!task.trim() || (!document.trim() && (!allowTextOnly || document))) throw new Error('Добавьте документ и укажите задачу.');
  if (!document && task.length > 100_000) throw new Error('Сообщение превышает 100 000 знаков.');
  if ((document && task.length > 4_000) || document.length > 100_000) throw new Error('Лимит: 100 000 знаков документов и 4 000 знаков задачи.');
  if ((task + document).includes('[[AIA-')) throw new Error('Откройте текст без меток другого сеанса.');
  if (!detect) {
    await verifyLocal(request, settings, signal);
    detect = async block => {
      const reply = await request(settings.localAddress, '/api/chat', {
        local: true, signal, body: {
          model: settings.localModel, stream: false, format: SCHEMA,
          options: {temperature: 0, num_ctx: 8192, num_predict: 2048},
          messages: [{role: 'system', content: SYSTEM}, {role: 'user', content: block}],
        },
      });
      let items;
      try {
        items = JSON.parse(reply.message.content).entities;
        if (!reply.done || reply.done_reason === 'length' || !Array.isArray(items) || items.length > 350) throw new Error();
      } catch {
        throw new Error('Ollama вернула неполную разметку. Выберите другую локальную модель или разделите документ.');
      }
      return items;
    };
  }
  const blocks = document ? [task] : [];
  const chars = Array.from(document || task);
  for (let i = 0; i < chars.length; i += 4920) {
    blocks.push(chars.slice(i, i + 5200).join(''));
    if (i + 5200 >= chars.length) break;
  }
  const entities = [];
  let unmatched = 0;
  for (const [index, block] of blocks.entries()) {
    signal?.throwIfAborted();
    progress('Фрагмент ' + (index + 1) + ' из ' + blocks.length + '…');
    const items = await detect(block);
    if (!Array.isArray(items) || items.length > 350) throw new Error('Модель вернула неполную разметку.');
    for (const item of items) {
      const value = typeof item?.value === 'string' ? item.value.trim() : '';
      if (KINDS.includes(item?.kind) && value.length >= 2 && value.length <= 350 && matchesValue(block, value)) {
        entities.push({kind: item.kind, value});
      } else {
        unmatched++;
      }
    }
  }
  for (const value of linkTargets) {
    if (value.length >= 2 && matchesValue(document, value)) entities.push({kind: 'INTERNAL', value});
  }
  return createDraft(task, document, entities, unmatched);
}
