import test from 'node:test';
import assert from 'node:assert/strict';
import {extractPages} from './private-pdf.js';
import {localReader} from './private-readers.js';

const ops={paintImageXObject:17,paintInlineImageXObject:18,paintImageXObjectRepeat:19};
function source(entries) {
  const cleaned=[];
  return {
    cleaned, numPages:entries.length,
    async getPage(n) {
      const {items=[],image=false,fields=[]}=entries[n-1];
      return {
        pageNumber:n,
        getTextContent:async()=>({items}),
        getOperatorList:async()=>({fnArray:image?[17]:[]}),
        getAnnotations:async()=>fields,
        cleanup(){cleaned.push(n);}
      };
    }
  };
}

test('extracts PDF pages in order, OCRs scans and mixed headers, reads safe link targets as strings',async()=>{
  const pdf=source([
    {items:[{str:'test@'},{str:'example.org',hasEOL:true},{str:'Сайт'}],fields:[
      {subtype:'Link',url:'https://test.invalid/a'}, {subtype:'Link',url:'javascript:skip'},
      {subtype:'Link',url:'https://test.invalid/b',hidden:true},{subtype:'Widget',fieldValue:'Форма'},
      {subtype:'Widget',fieldValue:'password',password:true}
    ]}, {image:true}, {items:[{str:'Штамп'}],image:true}, {}
  ]);
  const stages=[],scans=[];
  const result=await extractPages(pdf,{ops,stage:s=>stages.push(s),recognize:async page=>{
    scans.push(page.pageNumber);
    return page.pageNumber===4?'':'Скан '+page.pageNumber;
  }});
  assert.deepEqual(scans,[2,3,4]);
  assert.deepEqual(pdf.cleaned,[1,2,3,4]);
  assert.deepEqual(result.links,['https://test.invalid/a']);
  assert.equal(result.text,'Страница 1\ntest@example.org\nСайт\nhttps://test.invalid/a\nФорма\n\nСтраница 2\nСкан 2\n\nСтраница 3\nШтамп\nСкан 3');
  assert.ok(stages.includes('Распознаю PDF · 2 из 4'));
});
test('does not silently continue after a page error or cancellation', async()=>{
  const pdf=source([{image:true},{image:true}]);
  await assert.rejects(extractPages(pdf,{ops,recognize:async()=>{throw Error('ошибка OCR');}}),/ошибка OCR/);
  const control=new AbortController();
  await assert.rejects(extractPages(pdf,{ops,signal:control.signal,recognize:async()=>{
    control.abort();return 'partial';
  }}), {name:'AbortError'});
  assert.deepEqual(pdf.cleaned,[1,1]);
});
test('rejects empty or oversized PDF instead of sending a partial result', async()=>{
  await assert.rejects(extractPages(source([{}]),{ops,recognize:async()=>''}),/не найден текст/);
  await assert.rejects(extractPages({numPages:501},{ops}),/500/);
  await assert.rejects(extractPages(source(Array(101).fill({image:true})),{ops,recognize:async()=>'строка'}),/100 страниц/);
  const pdf=source([{items:[{str:'a'.repeat(10_000_000)}]}]);
  await assert.rejects(extractPages(pdf,{ops}),/10 млн/);
  assert.deepEqual(pdf.cleaned,[1]);
});
test('cancelling OCR or Office reading terminates the worker immediately',async t=>{
  const previous=globalThis.Worker;
  t.after(()=>{if(previous)globalThis.Worker=previous;else delete globalThis.Worker;});
  let closed=0;
  globalThis.Worker=class {
    constructor(url){assert.match(url,/^\/static\/private-v1\/(ocr\.js|legacy\.mjs)$/);}
    postMessage(){}
    terminate(){closed++;}
  };
  for (const legacy of [false,true]) {
    const control=new AbortController(),reader=localReader(control.signal,legacy);
    const pending=reader.read(legacy?'doc':'page',new Uint8Array(10));
    control.abort();
    await assert.rejects(pending,{name:'AbortError'});
    reader.close();
  }
  assert.equal(closed,2);
});

test('PDF text beyond the former 100k boundary includes the last page',async()=>{
  const pdf=source([{items:[{str:'а'.repeat(100_001)}]},{items:[{str:'Последнее условие'}]}]);
  const result=await extractPages(pdf,{ops});
  assert.ok(result.text.endsWith('Последнее условие'));
  assert.deepEqual(pdf.cleaned,[1,2]);
});
