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

// Pinned binary sizes from deploy/prepare_audio.py. Include the WASM runtime,
// which Transformers' model progress callback does not report.
const runtime = 'ort-wasm-simd-threaded.jsep.wasm';
const binaries = new Map([
  [runtime, 21596019],
  ['onnx/encoder_model_quantized.onnx', 23200850],
  ['onnx/decoder_model_merged_quantized.onnx', 53707539],
]);
const size = [...binaries.values()].reduce((a,b) => a+b);

async function loadWhisper() {
  const cachedFiles = new Set(), received = new Map();
  try {
    const cache = await caches.open('transformers-cache');
    const keys = new Set((await cache.keys()).map(key => key.url));
    for (const [name, bytes] of binaries) {
      if (name !== runtime && keys.has(new URL('./speech-v1/model/' + name, import.meta.url).href)) {
        cachedFiles.add(name);
        received.set(name, bytes);
      }
    }
  } catch { /* Cache Storage can be disabled. */ }
  const started = performance.now();
  let last = -Infinity;
  function update(name, bytes) {
    if (!binaries.has(name) || (name !== runtime && cachedFiles.has(name))) return;
    received.set(name, Math.min(bytes, binaries.get(name)));
    const now = performance.now();
    let cached = 0, loaded = 0;
    for (const [file, count] of received) {
      loaded += count;
      if (cachedFiles.has(file)) cached += count;
    }
    if (now - last < 120 && loaded < size) return;
    last = now;
    self.postMessage({phase:'model', loaded, size, cached, elapsed:(now - started) / 1000});
  }
  update(runtime, 0);
  const runtimeURL = new URL('./speech-v1/' + runtime, import.meta.url).href;
  const response = await fetch(runtimeURL);
  if (!response.ok) throw Error();
  const reader = response.body.getReader();
  const binary = new Uint8Array(binaries.get(runtime));
  let offset = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    binary.set(value, offset);
    offset += value.byteLength;
    if (offset < binary.length) update(runtime, offset);
  }
  if (offset !== binary.length) throw Error();
  const timing = performance.getEntriesByName(runtimeURL).at(-1);
  if (timing?.transferSize === 0 && timing.decodedBodySize) cachedFiles.add(runtime);
  update(runtime, offset);
  wasm.wasmBinary = binary;
  return pipeline('automatic-speech-recognition', 'model', {
    device:'wasm', dtype:'q8', local_files_only:true,
    progress_callback: event => {
      if (event.status === 'progress') update(event.file, event.loaded);
    },
  });
}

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
    const recognizer = await loadWhisper();
    wasm.wasmBinary = undefined;
    loaded = true;
    const parts = [];
    const progress = position => self.postMessage({phase:'speech', seconds:position/rate, total:samples.length/rate});
    for (let start = 0; start < samples.length;) {
      const end = boundary(samples, start);
      progress(start);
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
              progress(position);
            }
          }),
        });
        if (text.trim()) parts.push(text.trim());
      }
      start = end;
    }
    self.postMessage({phase: 'done', text: parts.join('\n')});
  } catch {
    self.postMessage({phase: 'error', code: loaded ? 'failed' : 'model_load', message: loaded ? 'Не удалось распознать речь. Попробуйте более короткую запись.' :
      'Не удалось загрузить модель распознавания. Проверьте подключение и доступность Whisper на сервере.'});
  }
};
