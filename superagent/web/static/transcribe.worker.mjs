import {transcriptStream} from './transcript-stream.mjs';
import {env, pipeline} from './speech-v1/transformers.min.js';

env.allowLocalModels = true;
env.allowRemoteModels = false;
env.localModelPath = '/static/speech-v1/';
const wasm = env.backends.onnx.wasm;
wasm.numThreads = 1;
wasm.proxy = false;
wasm.wasmPaths = new URL('./speech-v1/', import.meta.url).href;

const rate = 16000;

// Choose a quiet boundary in the last few seconds of each two-minute batch.
function boundary(samples, start) {
  if (samples.length - start <= 120 * rate) return samples.length;
  let end = start + 118 * rate, best = Infinity;
  for (let i = end; i >= start + 110 * rate; i -= 800) {
    let energy = 0;
    for (let j = i - 3200; j < i + 3200; j++) energy += samples[j] ** 2;
    if (energy < best) { best = energy; end = i; }
  }
  return end;
}

self.onmessage = async ({data: samples}) => {
  let loaded = false;
  try {
    const weights = new Map();
    let last = -1;
    const recognizer = await pipeline('automatic-speech-recognition', 'model', {
      device: 'wasm', dtype: 'q8', local_files_only: true,
      progress_callback: event => {
        if (event.status !== 'progress' || !event.file.endsWith('.onnx')) return;
        weights.set(event.file, event.loaded);
        // Combined byte size of the two pinned ONNX files in prepare_audio.py.
        const loadedBytes = Array.from(weights.values()).reduce((a,b) => a+b, 0);
        const percent = Math.min(100, Math.floor(100 * loadedBytes / (53707539 + 23200850)));
        if (percent > last) self.postMessage({phase: 'model', percent});
        last = percent;
      },
    });
    loaded = true;
    const parts = [];
    for (let start = 0; start < samples.length;) {
      const end = boundary(samples, start);
      self.postMessage({phase: 'speech', percent: start ? Math.floor(start * 100 / samples.length) : null});
      const audio = samples.subarray(start, end);
      if (audio.some(value => Math.abs(value) > 0.002)) {
        // Whisper merges overlapping windows so words at the boundary have context.
        let position = start;
        const {text} = await recognizer(audio, {
          language: 'ru', task: 'transcribe', chunk_length_s: 30, stride_length_s: 4,
          streamer: transcriptStream(recognizer.tokenizer, preview => {
            self.postMessage({phase: 'preview', text: [...parts, preview].join('\n')});
          }, () => {
            position += 22 * rate;
            if (position + 8 * rate < end) {
              self.postMessage({phase: 'speech', percent: Math.floor(position * 100 / samples.length)});
            }
          }),
        });
        if (text.trim()) parts.push(text.trim());
      }
      start = end;
    }
    self.postMessage({phase: 'done', text: parts.join('\n')});
  } catch {
    self.postMessage({phase: 'error', message: loaded ? 'Не удалось распознать речь. Попробуйте более короткую запись.' :
      'Не удалось загрузить модель распознавания. Проверьте подключение и доступность Whisper на сервере.'});
  }
};
