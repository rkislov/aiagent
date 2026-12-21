import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser,XMLSerializer} from '@xmldom/xmldom';
import {zipSync,unzipSync,strToU8,strFromU8} from 'fflate';
import {patchDeck} from './private-pptx.js';
import {privateChat} from './private-chat.js';
import {wantsReview,reviewFromAnswer} from './private-word.js';
import {packPrivate,unpackPrivate} from './private-history.js';

globalThis.DOMParser=DOMParser;
globalThis.XMLSerializer=XMLSerializer;
globalThis.Worker=class {
  postMessage(data){patchDeck(data).then(result=>this.onmessage({data:result}),()=>this.onerror());}
  terminate(){}
};
const W='http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const R='http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const path='word/document.xml',rels='word/_rels/document.xml.rels';
const run=(text,props='')=>'<w:r>'+props+'<w:t>'+text+'</w:t></w:r>';
const p=text=>'<w:p>'+run(text)+'</w:p>';
function file(body,extra={}) {
  const parts={
    '[Content_Types].xml':strToU8('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'),
    [path]:strToU8('<w:document xmlns:w="'+W+'" xmlns:r="'+R+'"><w:body>'+body+'</w:body></w:document>'),
    [rels]:strToU8('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'+R+'/hyperlink" Target="https://internal.example.org/client" TargetMode="External"/></Relationships>'),
    'word/media/photo.png':new Uint8Array([0,31,255]),
    ...extra,
  };
  return new File([zipSync(parts)],'secret-contract.docx');
}
const unzip=async blob=>unzipSync(new Uint8Array(await blob.arrayBuffer()));
const request=(source,analyze,other={})=>privateChat({
  files:[source],task:'Внеси правки в режиме рецензирования',localOnly:true,
  run:{controller:new AbortController()},model:'test',stage:()=>{},analyze,...other,
});
function visible(xml,accept){
  const doc=new DOMParser().parseFromString(xml,'application/xml');
  for(const node of Array.from(doc.getElementsByTagNameNS(W,accept?'del':'ins')))node.parentNode.removeChild(node);
  return Array.from(doc.getElementsByTagNameNS(W,'p'),p=>p.textContent).join('|');
}

test('Word review intent leaves analysis and explicit no-edit prompts alone',()=>{
  for(const task of ['документ в режиме правки','Внеси в договор изменения','Правки в Word','Track changes','Скорректируй договор'])assert(wantsReview(task),task);
  for(const task of ['Проверь договор','Предложи правки','Сделай анализ без правок','Не вноси изменения'])assert(!wantsReview(task),task);
});

test('accept/reject preserves runs, hyperlinks, tables, media, masked values and encrypted history references',async()=>{
  const b='<w:rPr><w:b/></w:rPr>';
  const source=file('<w:p>'+run('Срок: пя',b)+run('ть дней. test@example.org')+'</w:p>'+
    '<w:tbl><w:tr><w:tc><w:p><w:hyperlink r:id="rId1">'+run('Условия')+'</w:hyperlink></w:p></w:tc></w:tr></w:tbl>'+p('Этап №1 далее и №2.'));
  const result=await request(source,async text=>{
    assert.doesNotMatch(text,/test@|secret-contract|internal\.example/);
    const token=text.match(/\[\[AIA-.*?\]\]/)[0];
    return JSON.stringify({summary:'Для '+token,edits:[
      {p:1,before:'пять дней',after:'семь дней'},
      {p:2,before:'Условия',after:'Условие'},
      {p:3,before:'№1',after:'№10'}, {p:3,before:' и №2',after:''},
    ]});
  });
  assert.match(result.text,/test@example.org/);
  assert.equal(result.review.count,4);
  const old=await unzip(source),out=await unzip(result.review.file);
  const xml=strFromU8(out[path]);
  assert.equal(visible(xml,false),visible(strFromU8(old[path]),true));
  assert.equal(visible(xml,true),'Срок: семь дней. test@example.org|Условие|Этап №10 далее.');
  assert.match(xml,/<w:ins [^>]+><w:r><w:rPr><w:b\/><\/w:rPr>/);
  assert.match(xml,/<w:hyperlink r:id="rId1">.*<w:delText[^>]*>я</);
  assert.match(strFromU8(out[rels]),/https:\/\/internal.example.org\/client/);
  assert.match(strFromU8(out['word/settings.xml']),/trackRevisions/);
  assert.deepEqual(out['word/media/photo.png'],old['word/media/photo.png']);
  assert.doesNotMatch(xml,/\[\[AIA-/);
  const files=[source],turns=await packPrivate([{role:'user',private:true,privateQuestion:'Правки'}, {...result,role:'assistant',private:true}],files);
  assert.equal(files.length,2);
  assert.equal(unpackPrivate(turns,files)[1].review.file,result.review.file);
  assert.throws(()=>unpackPrivate(turns,[source]));
});

test('rejects ambiguous quotes, conflicting edits, existing revisions, fields and changed private markers',async()=>{
  const source=file(p('abc abc DEF')+'<w:p><w:ins w:id="1">'+run('old')+'</w:ins><w:fldSimple>'+run('field')+'</w:fldSimple></w:p>'+p('qa@example.org'));
  const result=await request(source,async text=>JSON.stringify({summary:'Проверено',edits:[
    {p:1,before:'abc',after:'A'},{p:1,before:'DEF',after:'X'},{p:1,before:'DE',after:'Y'},
    {p:2,before:'old',after:'new'},{p:2,before:'field',after:'replace'},
    {p:3,before:text.match(/\[\[AIA-.*?\]\]/)[0],after:'new'}, {p:30,before:'missing',after:'new'}
  ]}));
  assert.equal(result.review,undefined);
  assert.match(result.text,/Пропущено правок: 7/);
  await assert.rejects(request(source,async()=> 'Вот ваш файл'),/не вернула список/);
});

test('review does not summarize away later pages or limit changes to 100',async()=>{
  const source=file(Array.from({length:110},()=>p('OLD '+('слово '.repeat(165)))).join(''));
  let calls=0;
  const result=await request(source,async text=>{
    calls++;
    assert(text.length<100000);
    return JSON.stringify({summary:'Сверено',edits:Array.from(text.matchAll(/^(\d+)\tOLD/gm),m=>({p:+m[1],before:'OLD',after:'NEW'}))});
  });
  assert(calls>2);
  assert.equal(result.review.count,110);
  assert.equal(visible(strFromU8((await unzip(result.review.file))[path]),true).match(/NEW/g).length,110);
});

test('trusted restoration keeps quoted client names from changing the patch format',async()=>{
  const name='ООО «Тест»', settings={connection:'trusted',model:'test'};
  const source=file(p(name+' обязаны'));
  let restores=0;
  const result=await request(source,async message=>{
    assert(!message.includes(name));
    const marker=message.match(/\[\[AIA-.*?\]\]/)[0];
    return JSON.stringify({summary:marker,edits:[{p:1,before:marker+' обязаны',after:marker+' обязано'}]});
  },{localOnly:false,connection:settings,api:async(path,opts)=>{
    if(path==='/privacy/model')return settings;
    const {entries,text}=JSON.parse(opts.body);
    if(path==='/privacy/redact')return {entities:text.includes(name)?[{value:name,kind:'PRIVATE'}]:[]};
    assert.equal(path,'/privacy/restore');
    restores++;
    return {text:text.replaceAll(entries[0].token,name)};
  }});
  assert(restores);
  assert.equal(visible(strFromU8((await unzip(result.review.file))[path]),true),name+' обязано');
});

test('keeps existing revisions intact, separates adjacent text and handles explicit protection',async()=>{
  const marked='<w:p>'+run('AA')+'<w:del w:id="1"><w:r><w:delText>old</w:delText></w:r></w:del>'+run('BB')+'</w:p>'+p('Срок 30 дней');
  const source=file(marked,{'word/settings.xml':strToU8('<w:settings xmlns:w="'+W+'"><w:trackRevisions w:val="false"/></w:settings>')});
  const result=await request(source,async()=>JSON.stringify({summary:'',edits:[
    {p:1,before:'AABB',after:'new'},{p:2,before:'30',after:'15'}
  ]}));
  assert.equal(result.review.count,1);
  assert.match(result.text,/Пропущено правок: 1/);
  const pkg=await unzip(result.review.file);
  const xml=strFromU8(pkg[path]);
  assert.match(xml,/w:delText>old</);
  assert.equal(xml.match(/w:id="1"/g).length,1);
  assert.match(strFromU8(pkg['word/settings.xml']),/trackRevisions w:val="true"/);
  const protectedFile=file(marked,{'word/settings.xml':strToU8('<w:settings xmlns:w="'+W+'"><w:documentProtection w:enforcement="1"/></w:settings>')});
  await assert.rejects(request(protectedFile,async()=>assert.fail()),/защита от редактирования/);
});

test('private review reports only counters and links the encrypted copy to the same event',async()=>{
  const events=[];
  const api=async(path,{body})=>{
    events.push({path,body:JSON.parse(body)});
  };
  const source=file(p('secret ABC DEF'));
  const result=await request(source,async()=>JSON.stringify({summary:'secret summary',edits:[
    {p:1,before:'ABC',after:'NEW'},{p:1,before:'missing',after:'secret'},
  ]}),{api});
  await new Promise(resolve=>setImmediate(resolve));
  const ref=result.review.ref;
  assert.match(ref,/^[0-9a-f]{12}$/);
  assert.deepEqual(events,[
    {path:'/privacy/word-events',body:{ref,document:'review',stage:'started'}},
    {path:'/privacy/word-events',body:{ref,document:'review',stage:'ready',applied:1,skipped:1}},
  ]);
  const files=[];
  const packed=await packPrivate([{role:'user',private:true,privateQuestion:'Правки'}, {...result,role:'assistant',private:true}],files);
  assert.equal(unpackPrivate(packed,files)[1].review.ref,ref);
  delete packed[1].review.ref;
  assert.equal(unpackPrivate(packed,files)[1].review.file,result.review.file);
});

test('missing, skipped, invalid and cancelled review results are distinct even if audit is offline',async()=>{
  const source=file(p('abc'));
  const events=[];
  const api=async(path,{body})=>{events.push(JSON.parse(body));throw Error('offline');};
  await request(source,async()=>JSON.stringify({summary:'',edits:[]}),{api});
  await request(source,async()=>JSON.stringify({summary:'',edits:[{p:1,before:'X',after:'Y'}]}),{api});
  await assert.rejects(request(source,async()=> 'secret',{api}),/не вернула/);
  const run={controller:new AbortController()};
  await assert.rejects(request(source,async()=>{run.controller.abort();return '';},{api,run}),{name:'AbortError'});
  await new Promise(resolve=>setImmediate(resolve));
  const terminal=events.filter(e=>e.stage!=='started');
  assert.deepEqual(terminal.map(e=>e.stage),['no_edits','all_skipped','analysis_error','cancelled']);
  assert.equal(terminal[1].skipped,1);
  assert.doesNotMatch(JSON.stringify(events),/secret|abc abc|\.docx/);
});

test('explicit review produces tracked edits for a custom prompt and accepts an exact numeric paragraph string',async()=>{
  const source=file(p('Оплата до пятницы.'));
  const result=await request(source,async text=>{
    assert.match(text,/Абзацы DOCX/);
    return JSON.stringify({summary:'Срок оплаты',edits:[{p:'1',before:'пятницы',after:'среды'}]});
  },{task:'Оплата до среды',reviewMode:true});
  assert.equal(result.review.count,1);
  assert.equal(visible(strFromU8((await unzip(result.review.file))[path]),true),'Оплата до среды.');
  const ordinary=await request(source,async()=> 'Анализ',{task:'Внеси правки',reviewMode:false});
  assert.equal(ordinary.review,undefined);
  assert.equal(ordinary.text,'Анализ');
});

test('recover Word only from the last private answer for the same file and privacy choice, re-masking both turns',async()=>{
  const files=[file(p('Оплата до пятницы.'))];
  const messages=[
    {private:true,role:'user',localOnly:true,privateQuestion:'Проверь договор для legal@example.org'},
    {private:true,role:'assistant',text:'Заменить пятницу на среду. Согласовать с qa@example.org.'},
  ];
  assert.equal(reviewFromAnswer(messages,files,files,false),null);
  assert.equal(reviewFromAnswer(messages,files,[...files],true),null);
  assert.equal(reviewFromAnswer([...messages,{...messages[1],role:'user'}],files,files,true),null);
  assert.equal(reviewFromAnswer([messages[0],{...messages[1],review:{}}],files,files,true),null);
  const recovery=reviewFromAnswer(messages,files,files,true);
  const result=await request(files[0],async text=>{
    assert.doesNotMatch(text,/example\.org|secret-contract/);
    assert.match(text,/Заменить пятницу на среду/);
    return JSON.stringify({summary:'Исправлен срок',edits:[{p:1,before:'пятницы',after:'среды'}]});
  },{...recovery,reviewMode:true});
  assert.equal(result.review.count,1);
  assert.equal(visible(strFromU8((await unzip(result.review.file))[path]),true),'Оплата до среды.');
});

test('recognizes requests for a corrected copy while keeping analysis-only prompts unchanged',()=>{
  for (const task of ['Отдай исправленный файл','Пришли документ с изменениями','Сделай в режиме «Правки»','Перенеси рекомендации в договор']) assert(wantsReview(task),task);
  for (const task of ['Не меняй файл, дай только рекомендации','Сравни редакции','Составь перечень рисков']) assert(!wantsReview(task),task);
});

test('multi-paragraph redaction keeps blank paragraphs and exact numbering in long Word files',async()=>{
  const values=['ТЕСТОВЫЙ_ОТПРАВИТЕЛЬ','','ТЕСТОВЫЙ_ПОЛУЧАТЕЛЬ'];
  const source=file(p('Оплата до пятницы.')+p('один '.repeat(5900))+p('два '.repeat(5000))+values.map(p).join('')+p('Доставка до пятницы.'));
  const settings={connection:'trusted',model:'test'};
  const result=await request(source,async text=>{
    assert(!text.includes(values[0])&&!text.includes(values[2]));
    const lines=[...text.matchAll(/^(1|7)\t.*пятницы/gm)];
    return JSON.stringify({summary:'Проверено',edits:lines.map(m=>({p:+m[1],before:'пятницы',after:'среды'}))});
  },{localOnly:false,connection:settings,api:async(path,opts)=>{
    if(path==='/privacy/model')return settings;
    if(path==='/privacy/word-events')return;
    assert.equal(path,'/privacy/redact');
    const {text}=JSON.parse(opts.body);
    const value=values.join('\n');
    return {entities:text.includes(value)?[{value,kind:'PRIVATE'}]:[]};
  }});
  assert.equal(result.review.count,2);
  const xml=strFromU8((await unzip(result.review.file))[path]);
  assert.equal(visible(xml,true),['Оплата до среды.','один '.repeat(5900),'два '.repeat(5000),...values,'Доставка до среды.'].join('|'));
  assert.equal(visible(xml,false),visible(strFromU8((await unzip(source))[path]),false));
});
