import base from '../../extensions/desktop-client/src/privacy-ner-weights.mjs';
import {classes, candidates, infer, posterior} from '../../extensions/desktop-client/src/privacy-ner-features.mjs';

export const labels = {PERSON:'Человек', ORG:'Организация', ADDRESS:'Адрес', INTERNAL:'Документ', PRIVATE:'Проект или продукт'};
// Wire format 1 is numeric and fixed length. Never transmit a vocabulary or text.
const traits = ['bias','size1','size2','size3','size4','quoted','bare','neutral','serial','mixed',
  'digits','latin','caps','titles','surname','namePair','given','genericStart','action'];
const features = ['', 'role_', 'company_', 'brand_', 'place_', 'document_', 'generic_']
  .flatMap(prefix=>traits.map(name=>prefix+name));
const scale=100000;
export function pack(weights) {
  return features.flatMap(key=>classes.map((_,i)=>Math.round((weights[key]?.[i] ?? 0)*scale)));
}
export function unpack({format, weights}) {
  if (format===1 && weights===null) return base;
  if (format!==1 || !Array.isArray(weights) || weights.length!==features.length*classes.length ||
      weights.some(x=>!Number.isInteger(x) || Math.abs(x)>1000000))
    throw Error('Не удалось проверить версию aiagent NER. Обновите страницу.');
  return Object.fromEntries(features.map((key,i)=>[key, weights.slice(i*classes.length,(i+1)*classes.length).map(x=>x/scale)]));
}

export function annotate(text, weights) {
  return Array.from(infer(text,weights), ({start,value,kind})=>({start,value,kind}));
}

function valid(text, entities) {
  let end=0;
  for (const {start,value,kind} of entities) {
    if (!Object.hasOwn(labels,kind) || typeof value!=='string' || value.trim().length<2 ||
        !Number.isInteger(start) || start<end || !text.startsWith(value,start)) return false;
    end=start+value.length;
  }
  return true;
}

export function mark(text, entities, start, end, kind) {
  const part=text.slice(start,end);
  start+=part.length-part.trimStart().length;
  const value=part.trim();
  const result=[...entities,{start,value,kind}].sort((a,b)=>a.start-b.start);
  if (!valid(text,result)) throw Error('Выделите от двух знаков. Для изменения границ сначала снимите старую метку.');
  return result;
}

export function splitText(text) {
  const pieces=[];
  for(let i=0;i<text.length;){
    let end=Math.min(text.length,i+1800);
    if(end<text.length){
      const tail=text.slice(i+801,end);
      const cut=Math.max(tail.lastIndexOf('\n'),tail.lastIndexOf('. '));
      const boundary=cut>=0?cut:tail.lastIndexOf(' ');
      if(boundary>=0) end=i+802+boundary;
      if(/[\uD800-\uDBFF]/.test(text[end-1])) end--;
    }
    const value=text.slice(i,end).trim();
    if(value) pieces.push(value);
    i=end;
  }
  if(!pieces.length) throw Error('Текст не найден.');
  return pieces;
}

export function readExamples(jsonl) {
  return jsonl.trim().split(/\r?\n/).map((line,i)=>{
    try{
      const {text,entities,test}=JSON.parse(line);
      if(typeof text!=='string'|| !text.trim() || !Array.isArray(entities) ||
          (test!==undefined && typeof test!=='boolean')) throw Error();
      const spans=entities.map(({start,value,kind})=>{
        if(start==null && text.indexOf(value)!==text.lastIndexOf(value)) throw Error();
        return {start:start??text.indexOf(value),value,kind};
      }).sort((a,b)=>a.start-b.start);
      if(!valid(text,spans)) throw Error();
      return {text,entities:spans,test:test===true};
    }catch{throw Error('Проверьте текст, категории и границы в строке '+(i+1)+' файла JSONL.');}
  });
}

function examplesOf({text,entities}) {
  if(!valid(text,entities)) throw Error('Проверьте разметку.');
  const samples=[];
  let at=0, matched=0;
  for (const {start,value,features} of candidates(text)) {
    while(at<entities.length && entities[at].start+entities[at].value.length<=start) at++;
    const entity=entities[at];
    if(entity && entity.start<start+value.length){
      // Never teach an overlapping fragment as negative.
      if(entity.start!==start || entity.value!==value) continue;
      matched++;
      samples.push([features, classes.indexOf(entity.kind)]);
    }else samples.push([features,0]);
  }
  return {samples, unsupported:entities.length-matched};
}
export function unsupportedCount(row){return examplesOf(row).unsupported;}

const idOf = span=>span.start+'|'+span.kind+'|'+span.value;
export function evaluate(rows,weights) {
  let hits=0,expected=0,extra=0;
  const mistakes=[];
  for (const row of rows) {
    const gold=new Set(row.entities.map(idOf));
    const guesses=annotate(row.text,weights);
    const found=new Set(guesses.map(idOf));
    expected+=gold.size;
    for(const entity of row.entities) {
      if(found.has(idOf(entity))) hits++;
      else mistakes.push({row,entity,type:'Пропуск'});
    }
    for(const entity of guesses) if(!gold.has(idOf(entity))){
      extra++;
      mistakes.push({row,entity,type:'Лишняя метка'});
    }
  }
  return {hits, expected, extra, mistakes};
}

const normalize=text=>text.trim().replace(/\s+/gu,' ').toLowerCase();
export async function fineTune(rows, reference, release, signal, progress=()=>{}) {
  const training=rows.filter(r=>r.reviewed && !r.test);
  const control=rows.filter(r=>r.reviewed && r.test);
  const sourceIds=new Set(control.map(r=>r.source));
  const tests=[...reference,...control];
  const held=new Set(tests.map(r=>normalize(r.text)));
  if(!training.length) throw Error('Проверьте и подтвердите хотя бы один обучающий фрагмент.');
  const seen=new Set(), samples=[];
  let unsupported=0;
  for (const row of training) {
    const key=normalize(row.text);
    if(held.has(key) || (row.source && sourceIds.has(row.source)))
      throw Error('Обучение и проверка пересекаются. Используйте разные документы.');
    if(seen.has(key)) throw Error('Найдены одинаковые обучающие фрагменты. Оставьте одну проверенную копию.');
    seen.add(key);
    const part=examplesOf(row);
    unsupported+=part.unsupported;
    for(const sample of part.samples) samples.push(sample);
  }
  if(!samples.length || (unsupported && !samples.some(([,target])=>target>0))) throw Error('Нет подходящих фрагментов для обучения. Проверьте границы и добавьте другие примеры.');
  const initial=unpack(release);
  const weights=unpack({format:1,weights:pack(initial)});
  let seed=108;
  // Anchor each update to the current release, keeping untouched features unchanged.
  for(let epoch=0;epoch<22;epoch++){
    for(let i=samples.length-1;i>0;i--){
      seed=(Math.imul(seed,1664525)+1013904223)>>>0;
      const j=Math.floor(seed/4294967296*(i+1));
      [samples[i],samples[j]]=[samples[j],samples[i]];
    }
    for(let i=0;i<samples.length;i++){
      if (i%1500===0) {
        progress(Math.floor((epoch+i/samples.length)*100/22));
        await new Promise(resolve=>setTimeout(resolve,0));
        signal?.throwIfAborted();
      }
      const [keys,target]=samples[i];
      const p=posterior(keys,weights);
      for(const key of keys){
        const w=weights[key];
        for(let j=0;j<w.length;j++){
          const delta=w[j]-(initial[key]?.[j]??0);
          w[j]=Math.max(-10,Math.min(10,w[j]+(.16/(1+.08*epoch))*((j===target?1:0)-p[j]-.015*delta)));
        }
      }
    }
  }
  const vector=pack(weights);
  const trained=unpack({format:1,weights:vector});
  const before=evaluate(tests,initial),after=evaluate(tests,trained);
  const baseBefore=evaluate(reference,initial),baseAfter=evaluate(reference,trained);
  const testBefore=evaluate(control,initial),testAfter=evaluate(control,trained);
  const regression=(a,b)=>b.hits<a.hits || b.extra>a.extra;
  const blocked=regression(baseBefore,baseAfter)||regression(testBefore,testAfter);
  const payload={format:1,revision:release.revision,weights:vector,reviewed:training.length,expected:after.expected,
    hits:after.hits,extra:after.extra,previous_hits:before.hits,previous_extra:before.extra};
  return {payload, before, after, unsupported, blocked, control:control.length,
    trainBefore:evaluate(training,initial),trainAfter:evaluate(training,trained),testBefore,testAfter};
}
