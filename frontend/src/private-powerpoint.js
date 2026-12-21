import {parseDeck, requestedDeck, speakerRequest} from './private-deck.js';
import {presentationBrief, profileFor, profiles} from './presentation-profiles.js';

// Only a trusted profile ID and the count may affect the formatting instruction.
// The request and filenames must never be copied into this unmasked prefix.
export function deckPlan(task, documents) {
  const brief = presentationBrief(task);
  const plan = requestedDeck(brief);
  if (!plan) return null;
  plan.style = profileFor(task).id;
  if (speakerRequest(brief)) plan.notes = true;
  if (plan.count || documents.length !== 1) return plan;
  const document = documents[0];
  let count = 0;
  for (const text of document.blocks || [document.text]) {
    for (const heading of text.matchAll(/^[ \t#*]*(?:Слайд|Slide)[ \t]+№?(\d+)(?=[\s.:)*—–-]|$)/gimu)) {
      if (Number(heading[1]) !== count + 1) return plan;
      count++;
    }
  }
  if (count) plan.count = requestedDeck(brief, count).count;
  return plan;
}

export function deckInstruction(plan) {
  if (!plan) return '';
  const profile = profiles.find(p => p.id === plan.style) ?? profiles[0];
  return 'Браузер соберёт и прикрепит редактируемый PowerPoint из твоего текста. '
    + (plan.count ? 'Число слайдов должно быть ровно ' + plan.count + '. Соблюдай заданную последовательность. ' :
      'Выбери количество слайдов по задаче, сохрани структуру исходных слайдов, если они заданы. ')
    + profile.direction + ' Учитывай пожелания автора и заданный порядок. '
    + (plan.count === 1 ? 'Для одного слайда сразу покажи суть без отдельной обложки. '
      : 'На обложке дай короткий заголовок и одну фразу о сути. Далее в заголовках формулируй выводы. ')
    + 'Меняй композицию по смыслу. Сформулируй, какой вопрос слушателя закрывает каждый слайд. '
    + 'Если несколько слайдов повторяют таблицу, оставь её для точных значений, а на других '
    + 'выдели различие вариантов, ключевую цифру или динамику. Сохрани все данные и запрошенные таблицы. '
    + 'Для сравнения дай две строки «Вариант — пояснение», '
    + 'для этапов от двух до пяти строк «Шаг или дата — результат» по порядку. '
    + 'Для диаграммы одного показателя дай от двух до пяти строк «Категория — число единица» '
    + 'с одинаковой единицей, без прочих строк. Для таблицы дай от 3 до 5 строк тезисов, '
    + 'первой строкой заголовки. В каждой строке от 2 до 4 ячеек через |, например «- Отдел | Май | Июнь». '
    + 'Отдельный важный показатель поставь в начало первого тезиса. Дай период и базу сравнения, когда они известны. '
    + 'Для главного вывода оставь один сильный аргумент. Убери повторы и общие фразы. '
    + 'Верни только содержимое слайдов в Markdown, без вводных фраз, пояснений, скриптов, картинок и ссылок для скачивания. '
    + 'Начинай каждый слайд строкой «# Заголовок» до 68 знаков. Для особого макета добавь после # '
    + 'одну метку из списка [сравнение], [этапы], [таблица], [диаграмма], [число], [вывод]. Например, «# [этапы] Как работает сервис». '
    + 'Затем от 1 до 5 строк формата «- Тезис» до 90 знаков каждая. '
    + 'После тезисов каждого слайда обязательна строка «> Заметки: текст выступления». '
    + (plan.notes ? 'Дай развёрнутое пояснение с опорой на материал. ' : 'Дай две короткие фразы для выступающего. ')
    + 'Пиши так, чтобы текст можно было произнести вслух. Объясни значение фактов, свяжи со следующим слайдом, в конце подведи итог. '
    + 'Между слайдами ставь отдельную строку из трёх дефисов (---). Один вывод на слайд. Приводи конкретные факты, ключевые показатели и единицы измерения из источника. '
    + 'Не придумывай данные. Копируй метки замен дословно.\n\n';
}

// Decode only known layout hints, before restoring anything from the source.
// The chat, private history and Word export receive plain Markdown.
const hints = new Map([
  ['сравнение', 'compare'], ['этапы', 'timeline'], ['число', 'metric'],
  ['вывод', 'statement'], ['диаграмма', 'chart'], ['таблица', 'table'],
]);

export function deckAnswer(answer) {
  const layouts = [];
  let current;
  const text = answer.replace(/\x0b|_x000[bB]_/g,' ').split(/\r?\n/).map(line => {
    const heading = /^([ \t]*#{1,6}[ \t]+)(?:\[([а-яё]+)\][ \t]+)?/iu.exec(line);
    if (heading) {
      current = hints.get(heading[2]?.toLowerCase());
      layouts.push(current ?? 'auto');
      return current ? heading[1] + line.slice(heading[0].length) : line;
    }
    if (line.trim() === '---') current = null;
    // Also accept a standard Markdown table, but only on a tagged slide.
    if (current === 'table') {
      const row = /^\s*(?:[-*•]\s+)?\|(.+\|.+)\|\s*$/.exec(line)?.[1];
      if (row) return row.split('|').every(cell=>/^:?-{2,}:?$/.test(cell.trim())) ? null : '- ' + row.trim();
    }
    return line;
  }).filter(line => line !== null).join('\n');
  return {text, layouts};
}

export function renderOffice(slides, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const worker = new Worker('/static/private-v1/powerpoint.mjs?v=5', {type:'module'});
    const stop = () => finish(signal.reason);
    function finish(error, bytes) {
      clearTimeout(timer);
      signal.removeEventListener('abort', stop);
      worker.terminate();
      if (error) reject(error);
      else resolve(bytes);
    }
    const timer = setTimeout(() => finish(Error()), 120000);
    signal.addEventListener('abort', stop, {once:true});
    worker.onerror = worker.onmessageerror = () => finish(Error());
    worker.onmessage = ({data}) => {
      if (data instanceof Uint8Array && data[0] === 80 && data[1] === 75) finish(null, data);
      else finish(Error());
    };
    try { worker.postMessage(slides); }
    catch { finish(Error()); }
  });
}

export async function copyPowerPoint({source,count}, updates, signal) {
  try {
    const bytes=await renderOffice({source,updates},signal);
    signal.throwIfAborted();
    return {count,file:new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.presentationml.presentation'})};
  } catch {
    signal.throwIfAborted();
    throw Error('Не удалось сохранить копию PPTX на устройстве. Проверьте формат, защиту и размер файла.');
  }
}

export async function makePowerPoint(plan, answer, draft, signal, layouts = []) {
  // Parse before replacing placeholders so a restored string containing Markdown
  // can never introduce slide boundaries, formatting, URLs or instructions.
  const pages = parseDeck(answer, plan.count);
  const slides = pages.map(({title, lines, notes}, i) => {
    const restored = lines.map(line => draft.restore(line));
    let layout = layouts[i] ?? 'auto';
    // Never infer numeric data from restored identifiers or undisclosed values.
    if (layout === 'chart' && restored.some((line, j) => line !== lines[j])) layout = 'text';
    if (layout === 'table' && restored.some((line, j) =>
      /[\r\n]/.test(line) || line.split('|').length !== lines[j].split('|').length)) layout = 'text';
    return {title:draft.restore(title), lines:restored, style:plan.style, layout,
      ...(notes ? {notes:draft.restore(notes)} : {})};
  });
  // Speaker cues stay local. The model may omit a note even when the slide
  // itself is complete. Use a fact from this page, never a new assertion.
  slides.forEach((page, i) => {
    if (page.notes?.trim()) return;
    const next = slides[i + 1]?.title;
    const fact = page.lines.find(line => /\d/.test(line)) || page.lines[0] || page.title;
    const cue = page.layout === 'chart' || page.layout === 'table'
      ? 'Сопоставьте значения и поясните, что они означают для слушателей.\n' + page.lines.join('\n')
      : 'Обратите внимание слушателей на тезис «' + fact + '». Объясните, почему это важно для них.';
    page.notes = next ? cue + '\nПерейдите к теме «' + next + '».' : cue;
  });
  try {
    const bytes = await renderOffice(slides, signal);
    signal.throwIfAborted();
    return {count: slides.length, file: new Blob([bytes], {
      type: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    })};
  } catch {
    signal.throwIfAborted();
    // Keep the text available, but never offer a partial download or log contents.
    return {error:'Не удалось собрать PPTX на устройстве. Проверьте доступность сайта и попросите сократить длинные слайды.'};
  }
}
