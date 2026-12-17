import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {fileDigest, libraryIndex, stageFile, uploadOfficeFile} from './officeUpload.js';
import {mergeAttachments, privateDocument, publishDocuments} from './chat-documents.js';
import {privateChat, validatePrivateFiles} from './private-chat.js';

const id='a'.repeat(32), second='b'.repeat(32);
const make=(value,name='visible.txt')=>new File([value],name);
const sha=data=>createHash('sha256').update(data).digest('hex');
const original='first@example.org';
const entry={id, name:'library.txt',sha256:sha(original),size:original.length,extension:'txt'};
const signal=new AbortController().signal;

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
  const {files,team}=await publishDocuments([file,other,other],{contract_file_id:file.id},signal);
  assert.deepEqual(files.map(item=>item.id),[id,second]);
  assert.equal(team.contract_file_id,id);
  assert.equal(writes,1);
});
