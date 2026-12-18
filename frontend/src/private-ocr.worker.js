// Dedicated worker. Only fixed same-origin assets can be fetched. No input,
// intermediate pages or recognized text are written to persistent storage.
import {gunzipSync} from 'fflate';

let engine, heif;
async function asset(name) {
  const response = await fetch('./'+name,{mode:'same-origin',redirect:'error'});
  if(!response.ok) throw Error();
  return new Uint8Array(await response.arrayBuffer());
}

async function start() {
  importScripts('./tesseract-core-lstm.js');
  const [wasmBinary,rus,eng]=await Promise.all([
    asset('tesseract-core-lstm.wasm'),asset('rus.bin'),asset('eng.bin')
  ]);
  const core=await self.TesseractCore({wasmBinary,print:()=>{},printErr:()=>{}});
  core.FS.writeFile('rus.traineddata',gunzipSync(rus));
  core.FS.writeFile('eng.traineddata',gunzipSync(eng));
  const api=new core.TessBaseAPI();
  if(api.Init(null,'rus+eng',1,null)!==0) throw Error();
  api.SetVariable('user_defined_dpi','200');
  return {api,core};
}

async function decodeHeif(bytes) {
  if(!heif) {
    importScripts('./heif.js');
    heif=await self.libheif();
  }
  const images=new heif.HeifDecoder().decode(bytes);
  try {
    const image=images[0];
    const width=image.get_width(),height=image.get_height();
    if(width<=0 || height<=0 || width*height>50000000) throw Error();
    const result=await new Promise(resolve=>image.display({
      width,height,data:new Uint8ClampedArray(width*height*4)
    },resolve));
    if(!result) throw Error();
    return createImageBitmap(new ImageData(result.data,width,height));
  } finally {for(const image of images) image.free?.();}
}

async function asPng(bytes,format) {
  const source = format==='heic'||format==='heif' ? await decodeHeif(bytes)
    : await createImageBitmap(new Blob([bytes],{type:'image/'+(format==='jpg'?'jpeg':format)}));
  try {
    const {width,height}=source;
    if(!width||!height||width*height>50000000) throw Error();
    const scale=Math.min(2,3000/Math.max(width,height),Math.sqrt(6000000/(height*width)));
    const canvas=new OffscreenCanvas(Math.max(1,Math.round(width*scale)),Math.max(1,Math.round(height*scale)));
    const ctx=canvas.getContext('2d',{alpha:false});
    ctx.fillStyle='white';
    ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(source,0,0,canvas.width,canvas.height);
    const png=await canvas.convertToBlob({type:'image/png'});
    return new Uint8Array(await png.arrayBuffer());
  } finally {source.close();}
}

self.onmessage=async ({data:{bytes,format}})=>{
  let error='decode';
  try {
    const image=format==='page'?bytes:await asPng(bytes,format);
    error='load';
    engine??=await start();
    const {api,core}=engine;
    error='recognize';
    core.FS.writeFile('/input',image);
    try {
      if(api.SetImageFile(1,0)===1) throw Error();
      api.SetPageSegMode(3);
      api.Recognize(null);
      let text=api.GetUTF8Text().trim();
      if(!text) {
        api.SetPageSegMode(6);
        api.Recognize(null);
        text=api.GetUTF8Text().trim();
      }
      self.postMessage({text});
    } finally {core.FS.unlink('/input');api.Clear();}
  } catch {self.postMessage({error});}
};
