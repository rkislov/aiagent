// Documents are decoded on this device. All optional code, fonts, language
// models and workers are served by aiagent, without document-derived URLs.
const root='/static/private-v1/';
const readerErrors={
  load:'Не удалось запустить распознавание на устройстве. Проверьте доступность компонентов OCR.',
  decode:'Не удалось прочитать изображение. Сохраните его как PNG или JPEG.',
  recognize:'Не удалось распознать текст. Попробуйте более чёткий скан.',
  legacy:'Не удалось прочитать файл. Сохраните его в современном формате Office или PDF.',
};

export function localReader(signal,legacy=false) {
  let worker;
  function close() {
    worker?.terminate();
    worker=null;
  }
  async function read(format,bytes) {
    signal?.throwIfAborted();
    if(!worker) {
      worker=legacy ? new Worker(root+'legacy.mjs',{type:'module'}) : new Worker(root+'ocr.js');
    }
    return new Promise((resolve,reject)=>{
      const timeout=setTimeout(()=>finish(Error('Чтение файла заняло больше двух минут. Разделите документ или уменьшите размер изображения.')),120000);
      function finish(error,value) {
        clearTimeout(timeout);
        signal?.removeEventListener('abort',cancel);
        worker.onmessage=worker.onerror=worker.onmessageerror=null;
        if(error) {close();reject(error);}
        else resolve(value);
      }
      const cancel=()=>finish(signal.reason||new DOMException('Остановлено','AbortError'));
      signal?.addEventListener('abort',cancel,{once:true});
      worker.onmessage=({data})=>{
        if(typeof data?.text!=='string') {
          const reason=legacy&&data?.detail || readerErrors[data?.error];
          finish(Error(reason || readerErrors[legacy?'legacy':'recognize']));
        } else finish(null,data);
      };
      worker.onerror=worker.onmessageerror=()=>finish(Error(readerErrors.load));
      try { worker.postMessage({format,bytes},[bytes.buffer]); }
      catch { finish(Error(readerErrors.load)); }
    });
  }
  return {read,close};
}

export async function readBinary(format,bytes,{signal,stage}={}) {
  const legacy=['doc','dot','rtf','xls','xlt','xlsb','ppt','pps','pot'].includes(format);
  if(!legacy) {
    // Do not feed HTML, SVG or arbitrary external references to a browser decoder.
    const head=String.fromCharCode(...bytes.subarray(0,16));
    const valid=format==='jpg'?head.startsWith('\xff\xd8\xff')
      :format==='png'?head.startsWith('\x89PNG\r\n\x1a\n')
      :format==='webp'?head.startsWith('RIFF')&&head.slice(8,12)==='WEBP'
      :(format==='heic'||format==='heif')&&head.slice(4,8)==='ftyp';
    if(!valid) throw Error(readerErrors.decode);
  }
  stage?.(legacy?'Читаю документ на устройстве':'Распознаю текст на изображении');
  const reader=localReader(signal,legacy);
  try {
    const {text,links=[]}=await reader.read(format,bytes);
    if(!text.trim()) throw Error(legacy?readerErrors.legacy:readerErrors.recognize);
    return {text,links};
  } finally {reader.close();}
}
