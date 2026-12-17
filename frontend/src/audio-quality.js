// These checks can spot obvious non-speech, not estimate word accuracy.
const eventName = /^(?:(?:играет|звучит|фоновая|громкая|тихая|весёлая|инструментальная) )?(?:музыка|музыкальная заставка|шум|фоновый шум|шумы|смех|тишина|пауза|аплодисменты|неразборчиво|неразборчивая речь|речь не распознана|music|background music|noise|silence|inaudible|applause|laughter)$/iu;
const eventOnly = text => text.length <= 100 && eventName.test(text.trim().replace(/^[\s.…:*!?♪♫—-]+|[\s.…:*!?♪♫—-]+$/gu,''));

function repeating(words) {
  if (words.length < 4) return false;
  const counts = new Map();
  let repeats = 0;
  for (const word of words) {
    const n = (counts.get(word) || 0) + 1;
    counts.set(word, n);
    if (n >= words.length * .8) return true;
  }
  if (words.length < 8) return false;
  const pairs = new Set();
  for (let i=1;i<words.length;i++) {
    const pair = words[i-1]+' '+words[i];
    if (pairs.has(pair)) repeats++;
    pairs.add(pair);
  }
  return repeats >= (words.length-1)*.65;
}

export function audioQuality(text, duration) {
  const plain = (text || '').toLowerCase()
    .replace(/[\[(【*]([^\])】*\n]{1,60})[\])】*]/gu, (match,name)=>eventOnly(name)?' ':match)
    .split('\n').filter(line=>!eventOnly(line)).join(' ');
  const tokens = plain.match(/[\p{L}\p{N}]+/gu) || [];
  const words = tokens.length;
  if (!words) return {level:'empty', words, message:'Речь не распознана. Проверьте звук или повторите распознавание.'};
  if (repeating(tokens)) return {level:'warning', words, message:'Много повторов. Проверьте текст.'};
  if (Number.isFinite(duration) && duration >= 20 && words*8 < duration) {
    return {level:'warning', words, message:'Мало слов для такой записи. Проверьте, вся ли речь попала в текст.'};
  }
  return {level:'ok', words, message:'Речь распознана'};
}

// Each card owns one recording. Preserve previous usable attempts across a
// failed retry. The user can compare one result per model before inserting.
export function nextResult(previous, attempt, id) {
  const quality = attempt.quality || audioQuality(attempt.text, attempt.duration);
  const versions = previous?.versions || [];
  const usable = quality.level !== 'empty' && !!attempt.text?.trim();
  return {
    ...attempt, quality, id, inserted:previous?.inserted,
    selection: usable ? 0 : previous?.selection || 0,
    versions: usable
      ? [{...attempt,quality}, ...versions.filter(v=>v.model !== attempt.model)]
      : versions,
  };
}

export function draftWithRecording(row) {
  const result = row.versions[row.selection];
  return result ? (result.partial?'Частичная расшифровка аудиозаписи':'Расшифровка аудиозаписи')+'\n'+result.text.trim() : '';
}

export function needsReview(row) {
  return !row.inserted || row.inserted !== draftWithRecording(row);
}
