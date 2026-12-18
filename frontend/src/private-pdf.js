import {unzipSync} from 'fflate';
import {localReader} from './private-readers.js';

const root='/static/private-v1/';
const maxPages=500, maxScans=100;
let resources;

// A fixed asset pack avoids fetching arbitrary names taken from untrusted PDFs.
class PdfData {
  async fetch({kind,filename}) {
    resources??=fetch(root+'pdf-data.zip',{mode:'same-origin',redirect:'error'}).then(async response=>{
      if(!response.ok) throw Error();
      return unzipSync(new Uint8Array(await response.arrayBuffer()));
    }).catch(error=>{resources=null;throw error;});
    const bytes=(await resources)[kind+'/'+filename];
    if(!bytes) throw Error('Нет локального ресурса PDF.');
    return bytes.slice();
  }
}

function pageText(items) {
  let text='';
  for(const item of items) {
    if(typeof item.str!=='string') continue;
    // PDF.js emits spacing and end-of-line information, including whitespace
    // between adjacent glyph runs. Do not split account numbers or email addresses.
    text+=item.str+(item.hasEOL?'\n':'');
    if(text.length>10_000_000) throw Error('Извлечено больше 10 млн знаков из PDF. Разделите документ.');
  }
  return text.replaceAll('\u0000','').trim();
}

async function scan(page,reader,signal) {
  const base=page.getViewport({scale:1});
  const scale=Math.min(3,3200/Math.max(base.width,base.height),Math.sqrt(6000000/(base.width*base.height)));
  const viewport=page.getViewport({scale});
  const canvas=document.createElement('canvas');
  canvas.width=Math.ceil(viewport.width);
  canvas.height=Math.ceil(viewport.height);
  const ctx=canvas.getContext('2d',{alpha:false,willReadFrequently:true});
  const render=page.render({canvas,canvasContext:ctx,viewport,background:'white'});
  const abort=()=>render.cancel();
  signal?.addEventListener('abort',abort,{once:true});
  try {
    await render.promise;
    signal?.throwIfAborted();
    // Truly blank pages do not require a language model or OCR.
    const rgba=ctx.getImageData(0,0,canvas.width,canvas.height).data;
    let ink=0;
    for(let i=0;i<rgba.length&&ink<30;i+=16) if(rgba[i]<220||rgba[i+1]<220||rgba[i+2]<220) ink++;
    if(ink<30) return '';
    const image=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!image) throw Error('Не удалось подготовить страницу PDF.');
    const {text}=await reader.read('page',new Uint8Array(await image.arrayBuffer()));
    if(!text.trim()) throw Error('Распознавание не нашло текста на странице '+page.pageNumber+'. Проверьте качество скана.');
    return text.trim();
  } finally {
    signal?.removeEventListener('abort',abort);
    canvas.width=canvas.height=0;
  }
}

export async function extractPages(pdf,{signal,stage,reader,ops,recognize=scan}) {
  if(!pdf.numPages||pdf.numPages>maxPages) throw Error('В PDF должно быть от 1 до 500 страниц.');
  let count=0,total=0;
  const pages=[],links=new Set();
  for(let n=1;n<=pdf.numPages;n++){
    signal?.throwIfAborted();
    stage?.('Читаю PDF · '+n+' из '+pdf.numPages);
    const page=await pdf.getPage(n);
    try {
      signal?.throwIfAborted();
      const content=await page.getTextContent();
      const original=pageText(content.items);
      let text=original;
      // A scanner can add a single electronic header over a full raster page.
      const weak=text.replace(/[^\p{L}\p{N}]/gu,'').length<100;
      const imageOps=[ops.paintImageXObject,ops.paintInlineImageXObject,ops.paintImageXObjectRepeat];
      const hybrid=weak&&!!text&&(await page.getOperatorList()).fnArray.some(op=>imageOps.includes(op));
      if(!text||hybrid||/\uFFFD{3,}/.test(text)) {
        if(++count>maxScans) throw Error('В PDF больше 100 страниц для распознавания. Разделите документ.');
        stage?.('Распознаю PDF · '+n+' из '+pdf.numPages);
        signal?.throwIfAborted();
        const recognized=await recognize(page,reader,signal);
        text=hybrid&&!recognized.includes(original)?original+'\n'+recognized:recognized;
      }
      signal?.throwIfAborted();
      // Read visible form values and link targets as strings only. Never invoke
      // annotation actions, evaluate scripts, or open attachments or URLs.
      const extra=new Set();
      for(const field of await page.getAnnotations({intent:'display'})){
        if(field.hidden||field.noView) continue;
        if(field.subtype==='Link' && typeof field.url==='string' && /^(https?:\/\/|mailto:|tel:)/i.test(field.url)){
          links.add(field.url);
          if(!text.includes(field.url)) extra.add(field.url);
        }
        if(field.subtype==='Widget' && !field.password && typeof field.fieldValue==='string' &&
            field.fieldValue.trim() && !text.includes(field.fieldValue)) extra.add(field.fieldValue);
      }
      const body=[text,...extra].filter(Boolean).join('\n').trim();
      if(body){
        const value='Страница '+n+'\n'+body;
        total+=value.length+(pages.length?2:0);
        if(total>10_000_000) throw Error('Извлечено больше 10 млн знаков из PDF. Разделите документ.');
        pages.push(value);
      }
    } finally {page.cleanup();}
  }
  if(!pages.length) throw Error('В PDF не найден текст. Проверьте качество документа.');
  return {text:pages.join('\n\n'),links:[...links]};
}

export async function pdfText(bytes,{signal,stage}={}) {
  if(!String.fromCharCode(...bytes.subarray(0,1024)).includes('%PDF-')) throw Error('Файл не является PDF.');
  signal?.throwIfAborted();
  const moduleUrl=root+'pdf.mjs';
  const pdfjs=await import(moduleUrl).catch(()=>{throw Error('Не удалось открыть модуль PDF. Обновите страницу.');});
  signal?.throwIfAborted();
  pdfjs.GlobalWorkerOptions.workerSrc=root+'pdf.worker.mjs';
  const job=pdfjs.getDocument({data:bytes,BinaryDataFactory:PdfData,useWorkerFetch:false,
    stopAtErrors:true,enableXfa:false,isEvalSupported:false,maxImageSize:50000000,verbosity:0});
  const reader=localReader(signal);
  const stop=()=>{job.destroy().catch(()=>{});};
  signal?.addEventListener('abort',stop,{once:true});
  try {
    const pdf=await job.promise;
    return await extractPages(pdf,{signal,stage,reader,ops:pdfjs.OPS});
  } catch(error) {
    signal?.throwIfAborted();
    if(error.name==='PasswordException') throw Error('PDF защищён паролем. Прикрепите разблокированную копию.');
    if(error.name==='Error' && /^[А-ЯЁ]/.test(error.message)) throw error;
    throw Error('Не удалось прочитать PDF. Проверьте файл или сохраните новую копию.');
  } finally {
    signal?.removeEventListener('abort',stop);
    reader.close();
    await job.destroy().catch(()=>{});
  }
}
