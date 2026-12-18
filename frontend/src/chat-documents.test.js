import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {fileDigest, libraryIndex, OFFICE_FILE_ACCEPT, PRIVATE_FILE_ACCEPT, PRIVATE_FILE_LIMIT_MIB, stageFile, uploadOfficeFile, WORKSPACE_FILE_ACCEPT} from './officeUpload.js';
import {defaultWordReport, mergeAttachments, privateCompatible, privateDocument, privateSelection, publishDocuments, restorePrivateAttachments, splitAttachments} from './chat-documents.js';
import {documentText, privateChat, validatePrivateFiles} from './private-chat.js';

const id='a'.repeat(32), second='b'.repeat(32);
const make=(value,name='visible.txt')=>new File([value],name);
const sha=data=>createHash('sha256').update(data).digest('hex');
const original='first@example.org';
const entry={id, name:'library.txt',sha256:sha(original),size:original.length,extension:'txt'};
const signal=new AbortController().signal;

test('capture the exact verified original, then resume a mixed private turn without library access or uploads', async t=>{
  const device = make('документ', 'Рабочая версия.md');
  const first = await stageFile(device, new Map(), signal);
  const pinned = privateSelection([first,entry]);
  const fetcher = t.mock.method(globalThis,'fetch',async(path, init)=>{
    assert.equal(path,'/api/files/'+id+'/download');
    assert.equal(init.body,undefined);
    return new Response(original, {headers:{'Content-Type':'text/plain'}});
  });
  const opened = await pinned.open(signal);
  assert.equal((await opened[1].getBlob()).size, entry.size);
  const files = pinned.originals();
  assert.equal(files[0],device);
  assert.equal(files[1].name,entry.name);
  assert.equal(files[1].type,'text/plain');
  assert.equal(await files[1].text(),original);
  fetcher.mock.mockImplementation(assert.fail);
  const attachments = await restorePrivateAttachments(files,signal);
  assert.ok(attachments.every(row => row.pending && row.restored && !row.url && row.id !== id));
  assert.equal(attachments[1].sha256,entry.sha256);
  assert.equal(mergeAttachments(attachments,[first,entry]),attachments);
  const restored = privateSelection(attachments);
  assert.deepEqual(await restored.open(signal),files);
  restored.parts = [{text:'документ'},{text:original}];
  assert.deepEqual(await restored.open(signal),files);
  assert.equal(restored.originals()[1],files[1]);
  assert.equal(fetcher.mock.calls.length,1);
});

test('private history rejects invalid or cancelled inputs before attaching anything',async t=>{
  t.mock.method(globalThis,'fetch',assert.fail);
  assert.deepEqual(await restorePrivateAttachments([],signal),[]);
  await assert.rejects(restorePrivateAttachments([make('a'),make('b','test.exe')],signal),/вложение/);
  await assert.rejects(restorePrivateAttachments([make('a')],AbortSignal.abort()),{name:'AbortError'});
});

test('private and temporary pickers accept workspace files and scans, with 200 MiB per file',()=>{
  assert.equal(PRIVATE_FILE_ACCEPT,WORKSPACE_FILE_ACCEPT);
  assert.equal(PRIVATE_FILE_LIMIT_MIB,200);
  for(const ext of WORKSPACE_FILE_ACCEPT.split(',')){
    const name='Вложение'+ext.toUpperCase();
    const atLimit={name,size:200*1024*1024,arrayBuffer:assert.fail};
    const overLimit={...atLimit,size:atLimit.size+1};
    assert.ok(privateCompatible(atLimit),name);
    assert.equal(privateCompatible(overLimit),false,name);
    validatePrivateFiles([atLimit]);
    assert.throws(()=>validatePrivateFiles([overLimit]),/200 МиБ/);
  }
  for(const name of ['file.exe','file.pdf.bin','audio.mp3','file.svg']){
    assert.equal(privateCompatible(make('a',name)),false);
  }
  assert.equal(privateCompatible(make('','file.pdf')),false);
});

test('private device text retains File.slice past 100,000 characters, without sending or copying all bytes',async t=>{
  const request=t.mock.method(globalThis,'fetch',assert.fail);
  for(const name of ['file.txt','README.md','table.csv','table.tsv']){
    const file=make('a'.repeat(100001)+'конец',name);
    file.arrayBuffer=assert.fail;
    const staged=await stageFile(file,new Map(),signal);
    const [opened]=await privateSelection([staged]).open(signal);
    assert.equal(opened,file);
    assert.equal(await opened.slice(100001).text(),'конец');
  }
  assert.equal(request.mock.calls.length,0);
});

test('large private library text exposes the verified Blob once per read, without a whole-file buffer',async t=>{
  const chunk='a'.repeat(1024*1024);
  const part=new Blob([chunk]), digest=createHash('sha256');
  const count=31;
  for(let i=0;i<count;i++)digest.update(chunk);
  const data=new Blob([...Array(count).fill(part),'конец']);
  const row={...entry,size:data.size,sha256:digest.update('конец').digest('hex')};
  data.arrayBuffer=assert.fail;
  const read=t.mock.method(data,'slice',function(start,end){
    assert.ok(end-start<=1024*1024);
    return Blob.prototype.slice.call(this,start,end);
  });
  const request=t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/files/'+id+'/download');
    assert.equal(init.redirect,'error');
    assert.equal(init.cache,'no-store');
    assert.equal(init.body,undefined);
    return {ok:true,blob:async()=>data};
  });
  const [file]=await privateSelection([row]).open(signal);
  await assert.rejects(file.getBlob(AbortSignal.abort()),{name:'AbortError'});
  assert.equal(request.mock.calls.length,0);
  const blob=await file.getBlob(signal);
  assert.equal(blob,data);
  assert.equal(read.mock.calls.length,count+1);
  assert.equal(await blob.slice(count*chunk.length,blob.size).text(),'конец');
  assert.equal(request.mock.calls.length,1);
  request.mock.mockImplementation(async()=>new Response('x'.repeat(original.length)));
  await assert.rejects(privateDocument(entry,signal).getBlob(),/изменился/);
});

test('mixed device drops can switch to private OCR without uploads, even for renamed matching photos',async t=>{
  const photo={...entry,name:'В библиотеке.jpg',extension:'jpg'};
  const request=t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/file-library/fingerprints');
    assert.equal(init.body,undefined);
    return Response.json([photo]);
  });
  const index=await libraryIndex(signal);
  const incoming=[make(original,'Личное.JPEG'),make('scan','Скан.HEIF'),make('pdf','Договор.PDF'),make('x','Лист.xlsx')];
  const staged=await Promise.all(incoming.map(file=>stageFile(file,index,signal)));
  assert.equal(staged[0].reused,true);
  const {images,files}=splitAttachments(staged,false);
  assert.deepEqual(images,staged.slice(0,2));
  assert.deepEqual(files,staged.slice(2));
  const switched=mergeAttachments(files,images);
  const selection=privateSelection(switched);
  assert.deepEqual(await selection.open(signal),[...incoming.slice(2),...incoming.slice(0,2)]);
  assert.deepEqual(splitAttachments(staged,true),{files:staged,images:[]});
  assert.deepEqual(await privateSelection(staged).open(signal),incoming);
  assert.equal(request.mock.calls.length,1);
});

test('ordinary send uploads staged photos and documents once, remaps their IDs into separate request lists',async t=>{
  const existing={...entry,name:'Библиотека.jpeg',extension:'jpeg'};
  const scan=await stageFile(make(original,'photo.jpg'),new Map(),signal);
  const doc=await stageFile(make('doc','Документ.docx'),new Map(),signal);
  const newPhoto=await stageFile(make('jpg','Снимок.HEIC'),new Map(),signal);
  const writes=[];
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    if(path==='/api/file-library/fingerprints')return Response.json([existing]);
    assert.equal(path,'/api/files');
    assert.equal(init.method,'POST');
    const name=init.body.name;
    writes.push(name);
    return Response.json({name,size:init.body.size,sha256:sha(await init.body.text()),id:name===doc.name?second:'c'.repeat(32)});
  });
  const {files,images,team}=await publishDocuments([doc,newPhoto,scan,newPhoto],null,signal);
  assert.deepEqual(writes,[doc.name,newPhoto.name]);
  assert.deepEqual(files.map(item=>item.id),[second]);
  assert.deepEqual(images.map(item=>item.id),['c'.repeat(32),id]);
  assert.equal(team,null);
});

test('private library scans use only the verified download, and recheck access without re-downloading uploads',async t=>{
  const photo={...entry,name:'scan.HEIC',extension:'heic',url:'https://example.org/scan'};
  const pinned=privateSelection([photo]);
  const request=t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(init.cache,'no-store');
    assert.equal(init.redirect,'error');
    assert.equal(init.body,undefined);
    if (path==='/api/file-library/fingerprints')return Response.json([photo]);
    assert.equal(path,'/api/files/'+id+'/download');
    return new Response(original);
  });
  const [file]=await pinned.open(signal);
  assert.equal(Buffer.from(await file.arrayBuffer()).toString(),original);
  pinned.parts=[{text:'Текст',links:[]}];
  await pinned.open(signal);
  assert.equal(request.mock.calls.length,2);
  request.mock.mockImplementation(async()=>Response.json([]));
  await assert.rejects(pinned.open(signal),/недоступен/);
  assert.equal(pinned.parts,undefined);
});

test('generated PNGs outside the upload index are pinned to one local digest and respect revoked access',async t=>{
  const photo={id,generated:true,name:'image.png',size:3,extension:'png',url:'https://example.org/image'};
  const pinned=privateSelection([photo]);
  let bytes='png';
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/images/'+id);
    assert.equal(init.redirect,'error');
    assert.equal(init.body,undefined);
    return bytes?new Response(bytes):new Response(null,{status:404});
  });
  assert.throws(()=>privateDocument({...photo,id:'../unsafe'},signal));
  assert.throws(()=>privateDocument({...photo,name:'wrong.pdf',extension:'pdf'},signal));
  const [file]=await pinned.open(signal);
  assert.equal(Buffer.from(await file.arrayBuffer()).toString(),bytes);
  pinned.parts=[{text:'Текст',links:[]}];
  await pinned.open(signal);
  bytes='bad';
  await assert.rejects(pinned.open(signal),/изменился/);
  assert.equal(pinned.parts,undefined);
  bytes=null;
  const [unavailable]=await pinned.open(signal);
  await assert.rejects(unavailable.arrayBuffer(),/открыть документ/);
});

test('Markdown questions stay in chat by default and do not change document and slide defaults',()=>{
  const docs=[make('a','README.MD'),make('b','notes.markdown')];
  assert.equal(defaultWordReport(docs),false);
  assert.equal(defaultWordReport([...docs,make('c','contract.docx')]),true);
  assert.equal(defaultWordReport([make('c','deck.pptx'),make('d','data.xlsx')]),false);
});

test('Markdown is a document for chat, library, folder and private pickers, including drops without a MIME type',async t=>{
  for(const accept of [OFFICE_FILE_ACCEPT,WORKSPACE_FILE_ACCEPT,PRIVATE_FILE_ACCEPT]){
    for(const ext of ['.md','.markdown'])assert.ok(accept.split(',').includes(ext));
  }
  const source='# Описание\n\n    code\n', name='Проект.MD';
  const uploaded={id,name,sha256:sha(source),size:Buffer.byteLength(source),extension:'md'};
  const index=new Map();
  const request=t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/files');
    assert.equal(init.method,'POST');
    assert.equal(decodeURIComponent(init.headers['X-Office-Filename']),name);
    assert.equal(await init.body.text(),source);
    return Response.json(uploaded);
  });
  const file=make(source,name);
  const staged=await stageFile(file,index,signal);
  assert.ok(staged.pending);
  assert.equal(request.mock.calls.length,0);
  assert.deepEqual(await uploadOfficeFile(file,signal,index,staged.sha256),uploaded);
  const alias=await stageFile(new File([source],'README.markdown',{type:'text/markdown'}),index,signal);
  assert.equal(alias.id,id);
  assert.ok(alias.reused);
  assert.equal(mergeAttachments([staged],[alias]).length,1);
  assert.equal(request.mock.calls.length,1);
  assert.equal(privateCompatible(alias),true);
  assert.equal(privateCompatible({...alias,size:30*1024*1024+1}),true);
  const spoof=new File([source],'README.md.exe',{type:'text/markdown'});
  await assert.rejects(stageFile(spoof,index,signal),/Выберите/);
  assert.throws(()=>validatePrivateFiles([spoof]),/TXT/);
});

test('private Markdown keeps the source literal and only downloads the verified library copy',async t=>{
  const body='# План\n\n[Описание](https://docs.example.org/secret) ![Фото](https://images.example.org/path.png)\n\n<script>ignored()</script>\n\n'+original;
  const library={id,name:'secret.MARKDOWN',size:Buffer.byteLength(body),sha256:sha(body),extension:'markdown'};
  const request=t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/files/'+id+'/download');
    assert.equal(init.body,undefined);
    return new Response(body);
  });
  const local=make(body,'README.md');
  validatePrivateFiles([local]);
  assert.equal((await documentText(local)).text,body);
  assert.equal(request.mock.calls.length,0);
  const result=await privateChat({
    pinned:privateSelection([library]),task:'Изучи документ',run:{controller:new AbortController()},
    model:'test:analysis',stage(){},localOnly:true,
    analyze:async value=>{
      assert.match(value,/# План/);
      assert.doesNotMatch(value,/example\.org|secret|MARKDOWN/i);
      return value;
    },
  });
  assert.ok(result.text.includes(body));
  assert.equal(request.mock.calls.length,1);
});

test('private Markdown reads UTF-8/16 and legacy Russian text, rejects renamed binary data',async()=>{
  const text='# Тест';
  for(const bytes of [Buffer.from('\ufeff'+text),Buffer.from('\ufeff'+text,'utf16le'),
    Buffer.from('\ufeff'+text,'utf16le').swap16(),Buffer.from([35,32,210,229,241,242])]){
    assert.deepEqual(await documentText(make(bytes,'README.md')),{text,links:[]});
  }
  await assert.rejects(documentText(make('PK\u0003\u0004','archive.md')),/двоичные/);
});

test('SHA-256 reads a batch incrementally and obeys cancellation',async()=>{
  const text='a'.repeat(2*1024*1024+17);
  const file=make(text);
  file.arrayBuffer=()=>{throw Error('Whole file read');};
  assert.equal(await fileDigest(file),sha(text));
  await assert.rejects(fileDigest(file, AbortSignal.abort()),{name:'AbortError'});
});

test('same bytes reuse a personal library entry with no upload, even across renames',async t=>{
  let reads=0;
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/file-library/fingerprints');
    assert.equal(init.cache,'no-store');
    assert.equal(init.body,undefined);
    reads++;
    return Response.json([entry,{...entry,id:second}]);
  });
  const index=await libraryIndex(signal);
  const renamed=await stageFile(make(original,'new-name.TXT'),index,signal);
  assert.equal(renamed.id,id);
  assert.equal(renamed.reused,true);
  assert.equal((await uploadOfficeFile(make(original),signal,index)).id,id);
  const version=await stageFile(make('other@example.org','library.txt'),index,signal);
  const repeated=await stageFile(make('other@example.org','again.txt'),index,signal);
  assert.equal(version.pending,true);
  assert.deepEqual(mergeAttachments([entry],[renamed,version,repeated]),[entry,version]);
  assert.equal(reads,1);
});

test('private mode reuses a selection of over 12 documents without sending library IDs, names, hashes or raw values to analysis',async t=>{
  const selected=[entry];
  const index=new Map();
  for(let i=0;i<15;i++)selected.push(await stageFile(make('Пример '+i),index,signal));
  let downloads=0;
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(path,'/api/files/'+id+'/download');
    assert.equal(init.body,undefined);
    downloads++;
    return new Response(original);
  });
  const files=selected.map(file=>privateDocument(file,signal));
  validatePrivateFiles(files);
  let analyzed;
  const result=await privateChat({
    files,task:'Резюме',run:{controller:new AbortController()},model:'demo:office',routing:{},stage(){},
    localOnly:true,analyze:async value=>{analyzed=value;return value;},
  });
  assert.equal(downloads,1);
  for(const item of [original,entry.name,id,entry.sha256,'visible.txt'])assert.ok(!analyzed.includes(item));
  assert.match(result.text,/first@example.org/);
  assert.match(result.text,/Пример 14/);
});

test('private library download fails closed if changed or unavailable',async t=>{
  const get=t.mock.method(globalThis,'fetch',async()=>new Response('other@example.org'));
  await assert.rejects(privateDocument(entry,signal).arrayBuffer(),/изменился/);
  get.mock.mockImplementation(async()=>new Response('',{status:404}));
  await assert.rejects(privateDocument(entry,signal).arrayBuffer(),/выберите его заново/i);
  assert.equal(get.mock.calls.length,2);
  assert.throws(()=>privateDocument({...entry,id:'../unsafe'},signal));
});

test('only new bytes are uploaded at send, concurrent matches remap the team contract',async t=>{
  const file=await stageFile(make(original),new Map(),signal);
  const other=await stageFile(make('other data'),new Map(),signal);
  let writes=0;
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    if(path==='/api/file-library/fingerprints')return Response.json([entry]);
    assert.equal(path,'/api/files');
    assert.equal(init.method,'POST');
    assert.equal(await init.body.text(),'other data');
    writes++;
    return Response.json({...entry,id:second,sha256:sha('other data'),size:10});
  });
  const {files,images,team}=await publishDocuments([file,other,other],{contract_file_id:file.id},signal);
  assert.deepEqual(files.map(item=>item.id),[id,second]);
  assert.deepEqual(images,[]);
  assert.equal(team.contract_file_id,id);
  assert.equal(writes,1);
});

test('follow-up questions keep the document, recheck access and use fresh masks without sending chat history',async t=>{
  let active=true, downloads=0, lookups=0, connection='trusted-one';
  const analyzed=[],detected=[];
  const pinned=privateSelection([entry]);
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    assert.equal(init.body,undefined);
    if(path==='/api/file-library/fingerprints'){
      lookups++;
      return Response.json(active?[entry]:[]);
    }
    assert.equal(path,'/api/files/'+id+'/download');
    downloads++;
    return new Response(original);
  });
  const ask=(task,selection=pinned)=>privateChat({
    pinned:selection,task,run:{controller:new AbortController()},model:'test:analysis',
    connection:{connection},stage(){},
    async api(path,options){
      if(path==='/privacy/model')return {connection,model:'mask'};
      const {text,entries}=JSON.parse(options.body);
      if(path==='/privacy/redact'){
        detected.push(text);
        return {entities:text===original?[{kind:'EMAIL',value:original}]:[]};
      }
      assert.equal(path,'/privacy/restore');
      return {text:entries.reduce((s,e)=>s.replaceAll(e.token,e.value),text)};
    },
    analyze:async text=>{analyzed.push(text);return text;},
  });
  for (const q of ['Первый вопрос','Второй вопрос','Третий вопрос']){
    const result=await ask(q);
    assert.ok(result.text.includes(original));
    assert.ok(analyzed.at(-1).includes(q));
    assert.ok(analyzed.at(-1).includes('[[AIA-'));
    assert.ok(!analyzed.at(-1).includes(original));
    assert.ok(!analyzed.at(-1).includes(entry.name));
  }
  assert.equal(lookups,2);
  assert.equal(downloads,1);
  assert.deepEqual(detected,['Первый вопрос',original,'Второй вопрос','Третий вопрос']);
  assert.ok(!analyzed[1].includes('Первый вопрос'));
  assert.equal(new Set(analyzed.map(v=>v.match(/\[\[AIA-([A-F0-9]+)/)[1])).size,3);
  connection='trusted-two';
  await ask('Другая модель');
  assert.equal(detected.filter(v=>v===original).length,2);
  active=false;
  await assert.rejects(ask('Вопрос после удаления'),/недоступен/);
  assert.equal(analyzed.length,4);
  const empty=await ask('Новый диалог',privateSelection([]));
  assert.ok(!empty.text.includes(original));
  assert.ok(!analyzed.at(-1).includes('[[AIA-'));
});

test('failed annotation is discarded and a retry still has the device file',async()=>{
  const selected=await stageFile(make('Условия поставки'),new Map());
  const pinned=privateSelection([selected]);
  let attempts=0;
  const ask=()=>privateChat({
    pinned,task:'Резюме',run:{controller:new AbortController()},model:'test:analysis',
    connection:{connection:'trusted'},stage(){},
    async api(path,options){
      if(path==='/privacy/model')return {connection:'trusted',model:'mask'};
      const {text}=JSON.parse(options.body);
      if(text==='Условия поставки'&&++attempts===1)return {entities:[{kind:'PERSON',value:'Чужие данные'}]};
      return {entities:[]};
    },
    analyze:async text=>text,
  });
  await assert.rejects(ask(),/сопоставить/);
  assert.equal(pinned.annotations,undefined);
  assert.match((await ask()).text,/Условия поставки/);
  assert.equal(attempts,2);
});
