import {audioError, transcribeOnServer} from './audio-server.js';
import {speechStats, transferStats} from './audio-progress.js';

export const AUDIO_ACCEPT = '.mp3,.m4a,.wav,.ogg,.oga,.opus,.webm,.aac,.flac,.weba';
const extensions = new Set(AUDIO_ACCEPT.split(','));
const rate = 16000, maxSeconds = 3600;
const tooLong = 'На устройстве можно распознать до часа записи. Разделите её на части.';

export function isAudioFile(file) {
  return extensions.has(file.name?.match(/\.[^.]+$/)?.[0].toLowerCase()) ||
    file.type?.startsWith('audio/') === true;
}

export function validateAudio(file) {
  if (!file.size || !isAudioFile(file)) throw audioError('invalid_audio', 'Выберите непустой аудиофайл.');
  if (file.size > 200 * 1024 * 1024) throw audioError('too_large');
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
async function recordingDuration(file, signal) {
  const player = new Audio();
  const url = URL.createObjectURL(file);
  let timer, cancel;
  try {
    await new Promise((resolve, reject) => {
      player.preload = 'metadata';
      player.onloadedmetadata = resolve;
      player.onerror = resolve;
      timer = setTimeout(resolve, 10000);
      cancel = () => reject(signal.reason);
      signal.addEventListener('abort', cancel, {once:true});
      player.src = url;
    });
    return Number.isFinite(player.duration) && player.duration > 0 ? player.duration : null;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', cancel);
    player.removeAttribute('src');
    player.load();
    URL.revokeObjectURL(url);
  }
}

export async function transcribeQueue(files, signal, progress, save, recognize = recordingRecognizer()) {
  const errors = [];
  for (const [index, file] of files.entries()) {
    if (signal.aborted) break;
    let preview = '';
    let status, percent, details;
    const update = () => progress({name: file.name, index, total: files.length, status, percent, preview, ...details});
    try {
      const text = await recognize(file, signal, (label, value, info) => {
        details = info;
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

export function needsAudioChoice(bytes, duration) {
  return bytes >= 20 * 1024 ** 2 || !Number.isFinite(duration) || duration <= 0 || duration >= 600;
}

function chooseTarget(file, duration, signal, progress) {
  return new Promise((resolve, reject) => {
    const cancel = () => reject(signal.reason);
    signal.addEventListener('abort', cancel, {once:true});
    progress('Где распознать запись?', null, {
      size:file.size, duration, localAllowed:duration == null || duration <= maxSeconds,
      choose:target => {
        signal.removeEventListener('abort', cancel);
        resolve(target);
      },
    });
  });
}

// Never pass recording metadata, file names, transcript text or exception messages to diagnostics.
function report(stage, code) {
  return fetch('/api/transcription/events', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({stage, code}),
  });
}

export function recordingRecognizer(isPrivate = () => true) {
  let diagnostics = Promise.resolve();
  return async (file, signal, progress, preview) => {
    let lastStage, server = false;
    const alwaysLocal = isPrivate();
    function stage(name, code) {
      if (!alwaysLocal && !isPrivate() && name !== lastStage) {
        // Keep audit stages ordered even over HTTP/2. Never delay recognition for logging.
        diagnostics = diagnostics.then(()=>isPrivate() ? undefined : report(name, code)).catch(()=>{});
      }
      lastStage = name;
    }
    try {
      signal.throwIfAborted();
      validateAudio(file);
      progress('Читаю сведения о записи…');
      const duration = await recordingDuration(file, signal);
      signal.throwIfAborted();
      if (duration > maxSeconds && (alwaysLocal || isPrivate())) throw audioError('too_long', tooLong);
      if (duration > 4 * maxSeconds) throw audioError('too_long');
      if (!alwaysLocal && !isPrivate() && needsAudioChoice(file.size, duration)) {
        const choice = await chooseTarget(file, duration, signal, progress);
        signal.throwIfAborted();
        if (choice === 'server' && !isPrivate()) {
          server = true;
          return await transcribeOnServer(file, signal, progress, preview);
        }
      }
      if (duration > maxSeconds) throw audioError('too_long', tooLong);
      stage('reading');
      progress('Читаю запись…');
      const buffer = await file.arrayBuffer();
      signal.throwIfAborted();
      stage('decoding');
      progress('Подготавливаю звук…');
      const mono = await decodeRecording(buffer, signal);
      signal.throwIfAborted();
      stage('model');
      const result = await transcribeLocally(mono, signal, progress, preview, stage);
      stage('done');
      return result;
    } catch (error) {
      if (server) {
        if (!signal.aborted && error.code === 'network') stage('error', 'network');
      } else if (signal.aborted) stage('cancelled');
      else {
        const known = ['invalid_audio','too_long','too_large','no_speech','model_load','decode','unsupported'];
        stage('error', known.includes(error.code) ? error.code : 'failed');
      }
      throw error;
    }
  };
}

async function decodeRecording(buffer, signal) {
  if (typeof OfflineAudioContext === 'undefined' || typeof Worker === 'undefined') {
    throw audioError('unsupported', 'Распознавание на устройстве недоступно. Обновите браузер.');
  }
  const decoded = await new OfflineAudioContext(1, 1, rate).decodeAudioData(buffer)
    .catch(() => { throw audioError('decode', 'Не удалось декодировать запись. Попробуйте MP3 или WAV.'); });
  signal.throwIfAborted();
  if (decoded.duration > maxSeconds) throw audioError('too_long', tooLong);
  const mono = new Float32Array(decoded.length);
  for (let c = 0; c < decoded.numberOfChannels; c++) {
    const channel = decoded.getChannelData(c);
    for (let i = 0; i < mono.length; i++) mono[i] += channel[i] / decoded.numberOfChannels;
  }
  return mono;
}

async function transcribeLocally(mono, signal, progress, preview, stage) {
  progress('Подготавливаю Whisper…');
  const worker = new Worker('/static/transcribe.worker.mjs?v=3', {type:'module'});
  let speechStarted, cancel;
  try {
    return await new Promise((resolve, reject) => {
      cancel = () => reject(signal.reason);
      signal.addEventListener('abort', cancel, {once:true});
      worker.onerror = () => reject(audioError('unsupported','Распознавание недоступно. Проверьте установку Whisper и обновите браузер.'));
      worker.onmessage = ({data}) => {
        if (signal.aborted) return;
        if (data.phase === 'preview') preview(data.text);
        if (data.phase === 'model') {
          const stats = transferStats(data.loaded, data.size, data.elapsed, data.cached);
          const title = data.cached === data.size ? 'Whisper в кэше' :
            stats.percent === 100 ? 'Запускаю Whisper…' : 'Загружаю Whisper';
          progress(title, stats.percent, stats);
        }
        if (data.phase === 'speech') {
          stage('speech');
          const now = performance.now();
          speechStarted ??= now;
          const stats = speechStats(data.seconds, data.total, (now - speechStarted) / 1000);
          progress('Распознаю речь', stats.percent, stats);
        }
        if (data.phase === 'error') reject(audioError(data.code, data.message));
        if (data.phase === 'done') {
          if (data.text) resolve(data.text);
          else reject(audioError('no_speech'));
        }
      };
      worker.postMessage(mono, [mono.buffer]);
    });
  } finally {
    signal.removeEventListener('abort', cancel);
    worker.terminate();
  }
}
