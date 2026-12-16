export const AUDIO_ACCEPT = '.mp3,.m4a,.wav,.ogg,.oga,.opus,.webm,.aac,.flac,.weba';
const extensions = new Set(AUDIO_ACCEPT.split(','));
const rate = 16000, maxSeconds = 3600;
const tooLong = 'Запись длиннее часа. Разделите её на части.';

export function isAudioFile(file) {
  return extensions.has(file.name?.match(/\.[^.]+$/)?.[0].toLowerCase()) ||
    file.type?.startsWith('audio/') === true;
}

export function validateAudio(file) {
  if (!file.size || !isAudioFile(file)) throw Error('Выберите непустой аудиофайл.');
  if (file.size > 200 * 1024 * 1024) throw Error('Выберите запись до 200 МиБ.');
}

export function appendTranscript(draft, text) {
  return draft.trim() ? draft + '\n\n' + text : text;
}

export function saveTranscript({name, text, partial}) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], {type:'text/plain;charset=utf-8'}));
  link.download = name.replace(/\.[^.]+$/, '') + (partial ? '_часть.txt' : '.txt');
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

// Check duration before allocating an uncompressed buffer. WebM can omit its duration.
async function checkDuration(file, signal) {
  const player = new Audio();
  const url = URL.createObjectURL(file);
  const unreadable = 'Браузер не смог открыть запись. Попробуйте MP3 или WAV.';
  try {
    await new Promise((resolve, reject) => {
      player.preload = 'metadata';
      player.onloadedmetadata = resolve;
      player.onerror = () => reject(Error(unreadable));
      signal.onabort = () => reject(signal.reason);
      player.src = url;
    });
    if (Number.isFinite(player.duration) && player.duration > maxSeconds) throw Error(tooLong);
  } finally {
    signal.onabort = null;
    player.removeAttribute('src');
    player.load();
    URL.revokeObjectURL(url);
  }
}

export async function transcribeQueue(files, signal, progress, save, recognize = transcribeAudio) {
  const errors = [];
  for (const [index, file] of files.entries()) {
    if (signal.aborted) break;
    let preview = '';
    let status, percent;
    const update = () => progress({name: file.name, index, total: files.length, status, percent, preview});
    try {
      const text = await recognize(file, signal, (label, value) => {
        status = label;
        percent = value;
        update();
      }, text => {
        preview = text;
        update();
      });
      if (!signal.aborted) save({name: file.name, text, partial: false});
    } catch (error) {
      // Only an explicit stop-and-keep action may insert a draft on cancellation.
      if (preview && (!signal.aborted || signal.reason === 'keep')) {
        save({name: file.name, text: preview, partial: true});
      }
      if (signal.aborted) break;
      errors.push(file.name + ' — ' + error.message);
    }
  }
  return errors;
}

async function transcribeAudio(file, signal, progress, preview) {
  validateAudio(file);
  signal.throwIfAborted();
  progress('Читаю запись…');
  await checkDuration(file, signal);
  signal.throwIfAborted();
  const buffer = await file.arrayBuffer();
  signal.throwIfAborted();
  const decoded = await new OfflineAudioContext(1, 1, rate).decodeAudioData(buffer)
    .catch(() => { throw Error('Не удалось декодировать запись. Попробуйте MP3 или WAV.'); });
  signal.throwIfAborted();
  if (decoded.duration > maxSeconds) throw Error(tooLong);
  const mono = new Float32Array(decoded.length);
  for (let c = 0; c < decoded.numberOfChannels; c++) {
    const channel = decoded.getChannelData(c);
    for (let i = 0; i < mono.length; i++) mono[i] += channel[i] / decoded.numberOfChannels;
  }
  progress('Загружаю Whisper · первый запуск около 100 МБ');
  const worker = new Worker('/static/transcribe.worker.mjs?v=2', {type:'module'});
  try {
    return await new Promise((resolve, reject) => {
      signal.onabort = () => reject(signal.reason);
      worker.onerror = () => reject(Error('Распознавание недоступно. Проверьте установку Whisper и обновите браузер.'));
      worker.onmessage = ({data}) => {
        if (signal.aborted) return;
        if (data.phase === 'preview') preview(data.text);
        if (data.phase === 'model') progress('Загружаю Whisper…', data.percent);
        if (data.phase === 'speech') progress('Распознаю речь…', data.percent);
        if (data.phase === 'error') reject(Error(data.message));
        if (data.phase === 'done') {
          if (data.text) resolve(data.text);
          else reject(Error('Не удалось разобрать речь. Проверьте громкость записи.'));
        }
      };
      worker.postMessage(mono, [mono.buffer]);
    });
  } finally {
    signal.onabort = null;
    worker.terminate();
  }
}
