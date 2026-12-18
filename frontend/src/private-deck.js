// Only the user's task determines the output format. Never infer it from a file or model reply.
export function speakerRequest(text) {
  const subject='(?:заметк[а-яё]*|ан{1,2}отаци[а-яё]*|текст выступления|для (?:спикера|докладчика|выступающего)|speaker notes)';
  return new RegExp(subject,'i').test(text) &&
    !new RegExp('(?:не (?:меняй|трогай|добавляй|изменяй)|сохрани|оставь|без(?: изменения)?) (?:старые |исходные )?'+subject+
      '|'+subject+' (?:оставь|сохрани|не трогай|не меняй|не изменяй)','i').test(text);
}
const slide = /^(?:слайд(?:а|ов|ы|ам|ами|ах|е|у|ом)?|slides?)$/;
const deck = /^(?:презентаци(?:я|ю|и|ей|й|ями|ям|ях)|пптх|п(?:ове|ау)рпоинте?|pptx?|powerpoint|presentations?|decks?)$/;
const create = /^(?:сдела(?:й|ть|йте)|созда(?:й|ть|йте)|состав(?:ь|ить|ьте)|напиш(?:и|ите)|собер(?:и|ите)|собрать|подготов(?:ь|ить|ьте)|сгенерир(?:уй|уйте|овать)|сформир(?:уй|уйте|овать)|нуж(?:на|ны|ен|но)|хочу|нарису(?:й|йте)|сверста(?:й|йте)|make|create|build|prepare|generate|produce|design|write|need|want)$/;
const convert = /^(?:(?:верн|передела|оформ|переоформ|переработа|обнов|пересобер|сохран|остав|перевед|преврат|адаптиру|сконвертиру|экспортиру|преобразу|выда|отда|да|пришл|отправ|прилож|сократ|улучш|редактиру|отредактиру|доработа)(?:й|йте|и|ите|ь|ьте|ть|ить)|save|export|convert|turn|rework|remake|revise|update|edit|preserve|keep|shorten|redesign|format|reformat|send|attach|give|provide|deliver|return)$/;
const prose = /^(?:анализ|разбор|проверку|рецензию|обзор|резюме|конспект|выводы|список|сводку|план|текст|структуру|сценарий|скрипт|код|инструкцию|отчет|таблицу|summary|review|analysis|outline|script|code|instructions|plan)$/;
const numbers = new Map();
for (const [value, words] of [
  'ноль нуля zero', 'один одна одного одном one', 'два две двух two', 'три трех three',
  'четыре четырех four', 'пять пяти five', 'шесть шести six', 'семь семи seven',
  'восемь восьми eight', 'девять девяти nine', 'десять десяти ten',
  'одиннадцать одиннадцати eleven', 'двенадцать двенадцати twelve',
  'тринадцать тринадцати thirteen', 'четырнадцать четырнадцати fourteen',
  'пятнадцать пятнадцати fifteen', 'шестнадцать шестнадцати sixteen',
  'семнадцать семнадцати seventeen', 'восемнадцать восемнадцати eighteen',
  'девятнадцать девятнадцати nineteen', 'двадцать двадцати twenty',
].entries()) for (const word of words.split(' ')) numbers.set(word, value);
for (const [value, words] of [
  [30, 'тридцать тридцати thirty'], [40, 'сорок сорока forty'], [50, 'пятьдесят пятидесяти fifty'],
  [60, 'шестьдесят шестидесяти sixty'], [70, 'семьдесят семидесяти seventy'],
  [80, 'восемьдесят восьмидесяти eighty'], [90, 'девяносто девяноста ninety'], [100, 'сто ста hundred'],
]) for (const word of words.split(' ')) numbers.set(word, value);

function positive(count) {
  if (!Number.isSafeInteger(count) || count < 1) throw Error('Укажите целое положительное число слайдов.');
  return count;
}

function slideCount(words, text) {
  if (/(?:^|[\s:])(?:[-−]\d+|\d+[,.]\d+)\s*-?\s*(?:слайд|slide)/.test(text)) {
    throw Error('Укажите целое положительное число слайдов.');
  }
  const explicit = /(?:количество слайдов|число слайдов|number of slides|slide count)\s*[:=—-]?\s*(\d+)/.exec(text);
  if (explicit) return positive(Number(explicit[1]));
  for (let i = words.length - 1; i >= 0; i--) {
    if (!slide.test(words[i])) continue;
    if (/^\d+$/.test(words[i - 1])) return positive(Number(words[i - 1]));
    let value = numbers.get(words[i - 1]);
    if (value == null) continue;
    let prev = i - 2;
    const tens = numbers.get(words[prev]);
    if (value < 10 && tens >= 20 && tens < 100) {
      value += tens;
      prev--;
    }
    if (value < 100 && numbers.get(words[prev]) === 100) value += 100;
    return positive(value);
  }
  return null;
}

export function requestedDeck(task, sourceCount = 0) {
  if (typeof task !== 'string') return null;
  const text = task.toLowerCase().replaceAll('ё', 'е');
  const words = text.match(/[а-яa-z0-9]+/g) || [];
  const isFormat = w => deck.test(w) || slide.test(w);
  if (!words.some(isFormat)) return null;
  // A short brief may start with the deliverable rather than a verb.
  if (/^\s*(?:презентация|pptx|powerpoint|presentation)\s+(?:на|из|of)\s+/u.test(text)
      && !/[?？]/.test(text)) {
    const count = slideCount(words, text);
    if (count != null) return {count};
  }
  for (let i = 0; i < words.length; i++) {
    const action = words[i];
    if (!create.test(action) && !convert.test(action)) continue;
    if (['не', 'not', 'как', 'how'].includes(words[i - 1]) || (words[i - 2] === 'how' && words[i - 1] === 'to')) continue;
    const rest = words.slice(i + 1, i + 16);
    const pos = rest.findIndex(isFormat);
    if (pos < 0 && !words.slice(Math.max(0, i - 4), i).some(isFormat)) continue;
    // A summary, outline or code sample about a deck is still a text request.
    const prefix = rest.slice(0, pos < 0 ? rest.length : pos);
    if (prefix.some(word => prose.test(word)) && !['в', 'виде', 'формате', 'as', 'into'].includes(prefix.at(-1))) continue;
    if (prefix.some(word => /^(?:проанализируй|проанализировать|проверь|проверить|оценить|найти|найди|analyze|check|review)$/.test(word))) continue;
    const specified = slideCount(words, text);
    const keep = convert.test(action) || prefix.some(word => convert.test(word))
      || /(?:все слайды|столько же|то же (?:число|количество)|same number|all slides)/.test(text);
    return {count:specified ?? (keep && sourceCount ? positive(sourceCount) : null)};
  }
  return null;
}

function malformed() {
  throw Error('Модель не разделила ответ на слайды с заголовками и тезисами. Повторите запрос или уточните структуру презентации.');
}

function clean(value) {
  return value
    .replace(/!\[[^\]\n]*\]\((?:[^()\n]|\([^()\n]*\))*\)/g, '')
    .replace(/!\[[^\]\n]*\]\[[^\]\n]*\]/g, '')
    .replace(/\[([^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)/g, '$1')
    .replace(/https?:\/\/\S+\.(?:png|jpe?g|gif|webp|svg|avif)(?:[?#]\S*)?(?=\s|$)/gi, '')
    .replace(/\*\*|__|~~|\x60/g, '')
    .replace(/(^|\s)([*_])([^*_\n]+)\2(?=\s|[.,!?;:]|$)/g, '$1$3')
    .trim();
}

export function parseDeck(answer, count = null) {
  if (count != null) positive(count);
  if (typeof answer !== 'string' || /(?:\x60{3}|~{3}|<\s*(?:html|script|img|code|iframe)\b|!\[[^\]]*\]\(data:)/i.test(answer)) malformed();
  if (/(?:не (?:могу|смогу|умею|поддерживаю)(?![а-яё])|(?:нет возможности|не получилось|не уда[её]тся) (?:создать|сформировать|прикрепить|приложить)|вот скрипт|(?:i|we) (?:can(?:not|'t|’t)|am unable|are unable)|from pptx import|pip install python-pptx)/i.test(answer)) {
    throw Error('Модель не подготовила слайды. Попросите её вернуть заголовки и тезисы без пояснений и кода.');
  }
  const slides = [];
  let current;
  for (const raw of answer.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    if (line === '---') {
      if (!current?.lines.length) malformed();
      current = null;
      continue;
    }
    if (/^!\[/.test(line) && !clean(line)) continue;
    if (!current) {
      const heading = /^#{1,6}\s+(.+)$/.exec(line);
      if (!heading) malformed();
      const title = clean(heading[1]).replace(/^(?:слайд|slide)\s*№?\s*\d+\s*(?:[.:\-–—)]\s*|\s+|$)/i, '').trim();
      if (!title) malformed();
      current = {title, lines:[]};
      slides.push(current);
      continue;
    }
    const speaker = /^>\s*(?:заметки(?: докладчика)?|notes)\s*:\s*(.+)$/i.exec(line);
    if (speaker && !current.notes && current.lines.length && speaker[1].length <= 2500) {
      current.notes = speaker[1];
      continue;
    }
    if (current.notes) malformed();
    const bullet = /^[-*•]\s+(.+)$/.exec(line);
    if (!bullet) malformed();
    const value = clean(bullet[1]);
    if (!value && /^!\[|^https?:\/\//i.test(bullet[1])) continue;
    if (!value || current.lines.length >= 5) malformed();
    current.lines.push(value);
  }
  if (!current?.lines.length) malformed();
  if (count != null && slides.length !== count) throw Error('Число слайдов не совпадает с заданным. Подготовлено ' + slides.length + ', требуется ' + count + '. Уточните структуру и повторите запрос.');
  return slides;
}
