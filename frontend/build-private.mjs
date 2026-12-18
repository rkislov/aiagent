// Bundle local readers separately. Opening the chat does not load PDF.js or OCR.
import {build} from 'esbuild';
import {chmod, copyFile, mkdir, readdir, readFile, writeFile} from 'node:fs/promises';
import {zipSync} from 'fflate';

const out = '../superagent/web/static/private-v1';
await mkdir(out,{recursive:true});
const copy = (source,name) => copyFile('node_modules/'+source,out+'/'+name);
const pdf = 'pdfjs-dist/';
await copy(pdf+'legacy/build/pdf.min.mjs','pdf.mjs');
await copy(pdf+'legacy/build/pdf.worker.min.mjs','pdf.worker.mjs');
const files = {};
for(const [kind,dir,ext] of [
  ['standardFontDataUrl','standard_fonts',/\.(ttf|pfb)$/],
  ['cMapUrl','cmaps',/\.bcmap$/],
  ['wasmUrl','wasm',/^(jbig2|openjpeg|qcms_bg)\.wasm$/],
]) {
  const folder='node_modules/'+pdf+dir;
  for(const name of (await readdir(folder)).sort().filter(f=>ext.test(f))) {
    files[kind+'/'+name]=await readFile(folder+'/'+name);
  }
}
await writeFile(out+'/pdf-data.zip',zipSync(files,{mtime:new Date(2020,0,1)}));
await copy('libheif-js/libheif-wasm/libheif-bundle.js','heif.js');
for(const ext of ['js','wasm']){
  const name='tesseract-core-lstm.'+ext;
  await copy('tesseract.js-core/'+name,name);
  await chmod(out+'/'+name,0o644);
}
for(const lang of ['rus','eng']){
  await copy('@tesseract.js-data/'+lang+'/4.0.0_best_int/'+lang+'.traineddata.gz',lang+'.bin');
}
await build({entryPoints:['src/private-ocr.worker.js'],outfile:out+'/ocr.js',bundle:true,
             target:'es2020',minify:true,legalComments:'inline'});
await build({entryPoints:['src/private-legacy-worker.js'],outfile:out+'/legacy.mjs',bundle:true,
             format:'esm',target:'es2020',minify:true,legalComments:'inline'});
await build({entryPoints:['src/private-powerpoint.worker.js'],outfile:out+'/powerpoint.mjs',bundle:true,
             format:'esm',target:'es2020',minify:true,legalComments:'inline'});
const licenses = [
  'pdfjs-dist/LICENSE','pdfjs-dist/cmaps/LICENSE','pdfjs-dist/standard_fonts/LICENSE_FOXIT',
  'pdfjs-dist/standard_fonts/LICENSE_LIBERATION','pdfjs-dist/wasm/LICENSE_JBIG2',
  'pdfjs-dist/wasm/LICENSE_OPENJPEG','pdfjs-dist/wasm/LICENSE_PDFJS_JBIG2',
  'pdfjs-dist/wasm/LICENSE_PDFJS_OPENJPEG','pdfjs-dist/wasm/LICENSE_PDFJS_QCMS',
  'pdfjs-dist/wasm/LICENSE_QCMS','tesseract.js-core/LICENSE','libheif-js/LICENSE',
  'libheif-js/libheif-wasm/LICENSE','fflate/LICENSE',
  '@mdgate/core/LICENSE','@mdgate/utils/LICENSE','@e965/xlsx/LICENSE',
  'pptxgenjs/LICENSE','jszip/LICENSE.markdown','pako/LICENSE','lie/license.md','immediate/LICENSE.txt',
  'readable-stream/LICENSE','core-util-is/LICENSE','inherits/LICENSE','safe-buffer/LICENSE',
  'string_decoder/LICENSE','util-deprecate/LICENSE','isarray/README.md','process-nextick-args/license.md','setimmediate/LICENSE.txt'
];
const notes = [
  'Local PDF, OCR, image and Office readers. Versions and sources are pinned in frontend/package-lock.json.',
  '@mdgate/containers, doc, ppt, rtf, core and utils: https://github.com/mdgate/converters (MIT).',
  'Tesseract rus+eng data: https://github.com/naptha/tessdata (Apache-2.0).',
  'libheif-js is distributed separately and may be replaced as heif.js. Source: https://github.com/catdad-experiments/libheif-js',
];
for(const file of licenses) notes.push(file,await readFile('node_modules/'+file,'utf8'));
await writeFile(out+'/LICENSES.txt',notes.join('\n\n'));
