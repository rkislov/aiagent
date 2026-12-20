import test from 'node:test';
import assert from 'node:assert/strict';
import {privateChat, documentText} from './private-chat.js';
import {turnValues} from './private-chunks.js';
import {privateSelection} from './chat-documents.js';
import {TOKEN} from '../../extensions/desktop-client/src/privacy.mjs';
import {deckPlan} from './private-powerpoint.js';

function fixture(...documents) {
  const connection={connection:'b'.repeat(64),model:'trusted'};
  const redacted=[],analysis=[],restores=[],stages=[];
  const files=documents.map((text,i)=>new File([text],'private-name-'+i+'.txt'));
  const opts={
    files,connection,task:'Подведи итог по всем материалам',model:'test:analysis',
    run:{controller:new AbortController()},stage:s=>stages.push(s),
    async api(path,options){
      if(path==='/privacy/model') return connection;
      const body=JSON.parse(options.body);
      if(path==='/privacy/redact'){
        redacted.push(body.text);
        assert.ok([...body.text].length<=5200);
        return {entities:body.text.includes('секрет Каштан')?[{kind:'PRIVATE',value:'Каштан'}]:[]};
      }
      if(path==='/privacy/restore'){
        restores.push(body);
        return {text:body.entries.reduce((s,e)=>s.replaceAll(e.token,e.value),body.text)};
      }
      assert.equal(path,'/privacy/runs');
      analysis.push(body.message);
      return {run_id:'id-'+analysis.length};
    },
    async poll(id,event){
      assert.equal(id,'id-'+analysis.length);
      const message=analysis.at(-1);
      const summary=message.match(/НАЧАЛО|КОНЕЦ|СЕРЕДИНА/g)||[];
      const markers=message.match(TOKEN)||[];
      event({type:'done',content:['вывод',...summary,...new Set(markers)].join(' ')});
    }
  };
  return {opts,analysis,redacted,restores,stages};
}

test('only an explicit deck request counts consecutive original slides',()=>{
  const source=[{text:'Слайд 1\nВведение\nСлайд 2\nРезультаты'}];
  assert.equal(deckPlan('Проверь данные в презентации',source),null);
  assert.equal(deckPlan('Переоформи презентацию в PPTX',source).count,2);
  assert.equal(deckPlan('Переделай презентацию на 6 слайдов',source).count,6);
  assert.equal(deckPlan('Переделай презентацию',[{text:'Слайд 7\nОшибка'}]).count,null);
});

test('PowerPoint is built in a local worker only after restoring approved data',async t=>{
  const {opts,analysis,restores}=fixture('секрет Каштан\n'+'Материал. '.repeat(13000));
  opts.task='Сделай PPTX, сохрани все шесть слайдов';
  const original=globalThis.Worker;
  t.after(()=>{if(original) globalThis.Worker=original; else delete globalThis.Worker;});
  let pages,closed=false;
  globalThis.Worker=class {
    constructor(url){assert.match(url,/^\/static\/private-v1\/powerpoint\.mjs/);}
    postMessage(slides){
      assert.ok(restores.length);
      pages=slides;
      this.onmessage({data:new Uint8Array([80,75,3,4])});
    }
    terminate(){closed=true;}
  };
  const poll=opts.poll;
  opts.poll=async(id,event)=>{
    const text=analysis.at(-1);
    if(!text.includes('редактируемый PowerPoint'))return poll(id,event);
    const tag=text.match(TOKEN)[0];
    event({type:'done',content:Array.from({length:6},(_,i)=>'# Раздел '+(i+1)+'\n- '+tag).join('\n---\n')});
  };
  const result=await privateChat(opts);
  assert.ok(analysis.length>=3);
  assert.equal(analysis.filter(s=>s.includes('редактируемый PowerPoint')).length,1);
  assert.match(analysis.at(-1),/ровно 6/);
  assert.doesNotMatch(analysis.join(''),/Каштан|private-name/);
  assert.equal(result.deck.count,6);
  assert.match(result.deck.file.type,/presentationml/);
  assert.equal(pages.length,6);
  assert.equal(pages[5].lines[0],'Каштан');
  assert.equal(closed,true);
});

test('private mode never presents a script, refusal or incomplete deck as a download',async()=>{
  for(const answer of ['В текущем чате я не могу создать и прикрепить бинарный файл .pptx.',
    'from pptx import Presentation', '# Готово\n- Один тезис']){
    const {opts}=fixture('Исходные материалы');
    opts.task='Подготовь презентацию на 6 слайдов';
    opts.analyze=async()=>answer;
    await assert.rejects(privateChat(opts),/слайд/);
  }
});

test('protects data across boundaries and uses late detections throughout the request',async()=>{
  // The number and identifier straddle a 48k window even without whitespace.
  const source='НАЧАЛО Каштан 📎 '.padEnd(47990,'-')+' СТО АА-127389'+';'.repeat(20000)+
    'СЕРЕДИНА team@example.org '+'факт '.repeat(13000)+'КОНЕЦ секрет Каштан team@example.org';
  const {opts,analysis,redacted,restores,stages}=fixture(source);
  opts.task='Сведения о Каштан';
  const result=await privateChat(opts);
  assert.ok(analysis.length>=4);
  assert.equal(analysis.filter(s=>s.includes('Заметки по всем частям')).length,1);
  assert.ok(analysis.every(s=>[...s].length<=100000));
  assert.doesNotMatch(analysis.join('\n'),/Каштан|team@|example\.org|АА-127|private-name/);
  assert.match(result.text,/НАЧАЛО СЕРЕДИНА КОНЕЦ/);
  assert.match(result.text,/team@example.org/);
  assert.match(result.text,/СТО АА-127389/);
  assert.equal(restores.length,1);
  assert.equal(restores[0].entries.filter(e=>e.value==='Каштан').length,1);
  assert.ok(redacted.some(s=>s.includes('СТО АА-127389')));
  assert.ok(stages.some(s=>s.includes('Анализ части 2 из')));
  assert.ok(stages.some(s=>s.includes('Собираю итог')));
});

test('one shared namespace for multiple files, fresh markers and no re-reading on follow-up',async()=>{
  const {opts,analysis,redacted}=fixture('НАЧАЛО '+'данные '.repeat(9500)+'team@example.org',
    'факты '.repeat(9800)+'team@example.org КОНЕЦ');
  opts.pinned=privateSelection(opts.files.map(device=>({device})));
  const one=await privateChat(opts);
  const detected=redacted.length;
  const first=analysis.at(-1).match(TOKEN);
  assert.match(one.text,/НАЧАЛО КОНЕЦ/);
  assert.equal(first.length,2);
  assert.equal(new Set(first).size,1);
  await privateChat({...opts,task:'Повтори вывод'});
  assert.equal(redacted.length,detected+1);
  assert.notEqual(analysis.at(-1).match(TOKEN)[0],first[0]);
});

test('temporary chat retains sensitive values across decoder boundaries only for the matching turn',()=>{
  assert.deepEqual(turnValues(['Маяк','Сапфир','Секрет'],['Начало МА','ЯК и Сап','фир']),['Маяк','Сапфир']);
});

test('incremental decoding keeps a UTF-8 character and URL across a byte slice, including in temporary chat',async()=>{
  const edge=256*1024;
  const source='-'.repeat(edge-1)+'🌿НАЧАЛО'+';'.repeat(edge-26)+'https://private.invalid/a КОНЕЦ';
  const {opts}=fixture(source);
  const [file]=opts.files;
  file.arrayBuffer=assert.fail;
  const part=await documentText(file,{segmented:true});
  assert.equal(part.blocks.join(''),source);
  const inputs=[];
  const result=await privateChat({...opts,files:[],context:['Вопрос\n',...part.blocks],localOnly:true,
    analyze:async message=>{
      inputs.push(message);
      return ['ответ',...message.match(/НАЧАЛО|КОНЕЦ/g)||[],...message.match(TOKEN)||[]].join(' ');
    }});
  assert.match(result.text,/НАЧАЛО КОНЕЦ/);
  assert.match(result.text,/https:\/\/private.invalid\/a/);
  assert.ok(inputs.every(s=>!s.includes('private.invalid')));
});

test('hierarchical aggregation bounds every call and carries both ends to the final answer',async()=>{
  const {opts}=fixture('НАЧАЛО '+'x'.repeat(600_000)+' КОНЕЦ');
  const sent=[];
  const result=await privateChat({...opts,localOnly:true,analyze:async m=>{
    sent.push(m);
    return [m.includes('НАЧАЛО')?'НАЧАЛО':'',m.includes('КОНЕЦ')?'КОНЕЦ':'','a'.repeat(12000)].join(' ');
  }});
  assert.ok(sent.every(m=>m.length<=100000));
  assert.ok(sent.some(m=>m.includes('Объединение ·')));
  assert.match(result.text,/НАЧАЛО КОНЕЦ/);
});

test('no analysis until all parts are validated, no restoration or final answer on interruption',async()=>{
  for (const reason of ['detect','analysis','abort','forged']) {
    const {opts,analysis,restores}=fixture('НАЧАЛО '+'a'.repeat(114000)+' КОНЕЦ');
    const api=opts.api,poll=opts.poll;
    opts.api=async(path,options)=>{
      if(reason==='detect'&&path==='/privacy/redact'&&JSON.parse(options.body).text.includes('КОНЕЦ'))
        return {entities:[{kind:'PERSON',value:'not present'}]};
      return api(path,options);
    };
    opts.poll=async(id,event)=>{
      if (id==='id-2') {
        if (reason==='analysis') return event({type:'error',error:'failure'});
        if (reason==='abort') opts.run.controller.abort();
        if (reason==='forged') return event({type:'done',content:'[[AIA-111111111111-ORG-1]]'});
      }
      await poll(id,event);
    };
    await assert.rejects(privateChat(opts),{detect:/сопоставить/,analysis:/failure/,abort:{name:'AbortError'},forged:/неизвестную/}[reason]);
    assert.equal(analysis.length,reason==='detect'?0:2);
    assert.deepEqual(restores,[]);
  }
});

test('replacement expansion cannot split a token or exceed the per-call budget',async()=>{
  const {opts,analysis}=fixture('team@example.org '.repeat(5500));
  const result=await privateChat(opts);
  assert.ok(analysis.length>=4);
  for (const message of analysis) {
    assert.ok(message.length<=100000);
    assert.doesNotMatch(message.replace(TOKEN,''),/AIA-|team@|\[\[|\]\]/);
  }
  assert.match(result.text,/team@example.org/);
});

test('keeps slide order and shows ranges when a long deck is analyzed by parts',async()=>{
  const slides=Array.from({length:180},(_,i)=>'Слайд '+(i+1)+'\n'+'содержание '.repeat(84));
  const {opts,analysis,stages}=fixture(slides.join('\n'));
  await privateChat(opts);
  const numbers=analysis.slice(0,-1).flatMap(message=>[...message.matchAll(/^Слайд (\d+)$/gm)].map(m=>Number(m[1])));
  assert.deepEqual(numbers,Array.from({length:180},(_,i)=>i+1));
  assert.ok(stages.some(label=>label.includes('слайды 1–')));
  assert.ok(stages.some(label=>label.includes('–180')));
  assert.ok(analysis.slice(0,-1).every(message=>/слайды \d+–\d+\nСлайд \d+\n/.test(message)));
});

test('keeps one analysis when the masked request fits and does not lose Unicode at a boundary',async()=>{
  const body='a'.repeat(47999)+'🌿'+'y'.repeat(51000);
  const {opts,analysis}=fixture(body);
  await privateChat(opts);
  assert.equal(analysis.length,1);
  assert.equal(analysis[0],'Задача\n'+opts.task+'\n\nДокумент\n'+body);
});

test('large contact lists have shared replacements even past 2500 unique values',async()=>{
  const source=Array.from({length:2600},(_,i)=>'Запись '+i+' user'+i+'@example.test').join('\n');
  const {opts}=fixture(source);
  const tokens=new Set();
  const result=await privateChat({...opts,localOnly:true,analyze:async m=>{
    assert.doesNotMatch(m,/@example/);
    const markers=m.match(TOKEN)||[];
    markers.forEach(x=>tokens.add(x));
    return 'Итог '+markers.at(-1);
  }});
  assert.equal(tokens.size,2600);
  assert.match(result.text,/user2599@example.test/);
});

test('trusted redactor overlap covers the end of one part right through the start of the next',async()=>{
  const value='КонтрольМаркер';
  const {opts,analysis}=fixture('a'.repeat(47995)+value+'z'.repeat(57000));
  const api=opts.api;
  opts.api=async(path,options)=>{
    if(path==='/privacy/redact'&&JSON.parse(options.body).text.includes(value))
      return {entities:[{kind:'PRIVATE',value}]};
    return api(path,options);
  };
  const result=await privateChat(opts);
  assert.doesNotMatch(analysis.join('\n'),/Контр|Маркер/);
  assert.match(result.text,/КонтрольМаркер/);
});

test('on-device NER masks repeated names across chunks even if the configured redactor omits them',async()=>{
  const {opts,analysis,redacted,stages}=fixture('Сведения об исполнителе. '.repeat(2050)+
    ' Директор Антон Дроздов. Проект «Рубиновый Мост».');
  opts.task='Уточни, кто такой Антон Дроздов и что такое Рубиновый Мост.';
  const result=await privateChat(opts);
  assert.ok(stages.some(label=>label.includes('aiagent NER')));
  assert.ok(redacted.some(raw=>raw.includes('Антон Дроздов')));
  assert.ok(analysis.length);
  assert.doesNotMatch(analysis.join(' '),/Антон|Дроздов|Рубиновый|Мост/);
  assert.match(result.text,/Антон Дроздов/);
  assert.match(result.text,/Рубиновый Мост/);
});

test('local only mode uses the embedded detector without a redaction request',async()=>{
  const {opts,redacted}=fixture('Компания Ветер. Проект «Ледяное Море».');
  const result=await privateChat({...opts,localOnly:true,analyze:async m=>{
    assert.doesNotMatch(m,/Ветер|Ледяное|Море/);
    return m;
  }});
  assert.deepEqual(redacted,[]);
  assert.match(result.text,/Компания Ветер/);
  assert.match(result.text,/Ледяное Море/);
});

test('one NER revision covers all parts and restores fine-tuned names after analysis',async()=>{
  const {fineTune}=await import('./ner-model.js');
  const text='Встречу организовала Лидия Громова.';
  const entities=[{start:text.indexOf('Лидия'),value:'Лидия Громова',kind:'PERSON'}];
  const {payload}=await fineTune([{text,entities,reviewed:true}],[],{format:1,revision:0,weights:null});
  for(const gap of ['','Материал. '.repeat(13000)]){
    const {opts,analysis}=fixture(text+' '+gap+text);
    const api=opts.api;
    let reads=0;
    opts.api=async(path,options)=>{
      if(path!=='/privacy/ner')return api(path,options);
      assert.equal(options.cache,'no-store');
      reads++;
      return payload;
    };
    const result=await privateChat({...opts,usePublishedNer:true});
    assert.equal(reads,1);
    assert.ok(analysis.length>=(gap?2:1));
    assert.doesNotMatch(analysis.join(' '),/Лидия|Громова/);
    assert.match(result.text,/Лидия Громова/);
  }
});
