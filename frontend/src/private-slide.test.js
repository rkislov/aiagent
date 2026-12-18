import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser, XMLSerializer} from '@xmldom/xmldom';
import {unzipSync,zipSync,strToU8,strFromU8} from 'fflate';
import {exportDeck,patchDeck} from './private-pptx.js';
import {slideRequest,selectSlide} from './private-slide.js';
import {privateChat} from './private-chat.js';
import {deckPlan,makePowerPoint} from './private-powerpoint.js';

globalThis.DOMParser=DOMParser;
globalThis.XMLSerializer=XMLSerializer;
globalThis.Worker=class {
  postMessage(data) {
    (Array.isArray(data) ? exportDeck(data) : patchDeck(data)).then(
      result=>this.onmessage({data:result}),()=>this.onerror());
  }
  terminate(){}
};
const signal=new AbortController().signal;
const draft={restore:value=>value};
const fixture=async()=>{
  const slides=[
    {title:'Закрытый раздел',lines:['Письмо директору'],notes:'Первый закрытый комментарий'},
    {title:'Второй раздел',lines:['Звонок test@sample.com'],notes:'Тайный комментарий'},
    {title:'Итоги',layout:'table',lines:['Сотрудник | Дата','Анна | Май','Олег | Март'],notes:'Итоговые заметки'},
  ];
  return unzipSync(await exportDeck(slides));
};
const file=parts=>new File([zipSync(parts)],'Проект.pptx');
const note=n=>'ppt/notesSlides/notesSlide'+n+'.xml';
const slide=n=>'ppt/slides/slide'+n+'.xml';
const run=(opts)=>privateChat({run:{controller:new AbortController()},files:[],localOnly:true,
  stage(){},model:'private:model',api(){assert.fail('unexpected API call')},...opts});
async function result(result) {return unzipSync(new Uint8Array(await result.deck.file.arrayBuffer()));}
function onlyChanged(before,after,changed) {
  assert.deepEqual(Object.keys(after).sort(),Object.keys(before).sort());
  assert.deepEqual(Object.keys(after).filter(k=>Buffer.compare(before[k],after[k])!==0),[changed]);
}

test('distinguish page numbers from new deck size, ambiguous instructions and review',()=>{
  for (const task of ['Проверь слайд 3','Собери презентацию на 2 слайда','Переделай презентацию на 3 слайда',
      'Сделай 1 слайд','Сделай анализ слайда 2','Как изменить 3-й слайд?']) assert.equal(slideRequest(task),null,task);
  for (const task of ['Поправь слайд №3','Измени третий кадр','Исправь на 3-м слайде текст',
    'Подзаголовок на третьем слайде поправь','Замени текст слайда 3','Edit slide 3']) assert.equal(slideRequest(task)?.index,3,task);
  for (const task of ['Поправь слайд 0','Поменяй только один кадр','Измени слайды 2 и 3','Измени слайд 1 и слайд 2'])
    assert.throws(()=>slideRequest(task),/номер одного/);
});

test('only the requested page is submitted after masking and only its XML changes in a full PPTX',async()=>{
  const parts=await fixture();
  const outcome=await run({task:'Поправь второй кадр',files:[file(parts)],context:'Другие документы',
    analyze:async prompt=>{
      assert.match(prompt,/Второй раздел/);
      assert.doesNotMatch(prompt,/Тайный|Закрытый|Анна|test@|Проект|Другие документы/);
      const token=prompt.match(/\[\[AIA-.*?\]\]/)[0];
      return '[1] Новое <название> & отдел\n[2] Связь '+token;
    }});
  assert.equal(outcome.deck.count,3);
  const updated=await result(outcome);
  onlyChanged(parts,updated,slide(2));
  assert.match(strFromU8(updated[slide(2)]),/Новое &lt;название&gt; &amp; отдел/);
  assert.match(strFromU8(updated[slide(2)]),/Связь test@sample.com/);
  const next=await run({task:'Обнови слайд 3',previousDeck:outcome.deck,analyze:async m=>{
    assert.match(m,/Итоги/);
    const id=m.match(/\[(\d+)\] Март/)[1];
    return '['+id+'] Апрель';
  }});
  const after=await result(next);
  onlyChanged(updated,after,slide(3));
  assert.match(strFromU8(after[slide(3)]),/Апрель/);
});

test('speaker notes are editable without altering the visible page or the other slides',async()=>{
  const parts=await fixture();
  const outcome=await run({files:[file(parts)],task:'Измени заметки на втором слайде',analyze:async message=>{
    assert.match(message,/Тайный комментарий/);
    assert.doesNotMatch(message,/Итоговые заметки/);
    return '> Заметки: Цена < объёма & выручка';
  }});
  const updated=await result(outcome);
  onlyChanged(parts,updated,note(2));
  assert.match(strFromU8(updated[note(2)]),/Цена &lt; объёма &amp; выручка/);
  assert.doesNotMatch(strFromU8(updated[note(2)]),/Тайный комментарий/);
});

test('first speaker notes are linked to a slide with no notes part',async()=>{
  const parts=await fixture();
  delete parts[note(2)];
  delete parts['ppt/notesSlides/_rels/notesSlide2.xml.rels'];
  const rel='ppt/slides/_rels/slide2.xml.rels';
  parts[rel]=strToU8(strFromU8(parts[rel]).replace(/<Relationship [^>]+notesSlide2.xml"\/>/,''));
  parts['[Content_Types].xml']=strToU8(strFromU8(parts['[Content_Types].xml']).replace(/<Override [^>]+notesSlide2\.xml[^>]+\/>/,''));
  const outcome=await run({files:[file(parts)],task:'Добавь заметки к слайду 2',analyze:async()=>'> Заметки: Выступление'});
  const updated=await result(outcome);
  assert.match(strFromU8(updated[note(2)]),/Выступление/);
  assert.match(strFromU8(updated[rel]),/notesSlides\/notesSlide2.xml/);
  assert.match(strFromU8(updated['[Content_Types].xml']),/notesSlides\/notesSlide2.xml/);
  assert.deepEqual(updated[slide(2)],parts[slide(2)]);
});

test('new decks carry speaker notes through verified token restoration without adding visible content',async()=>{
  const plan=deckPlan('Сделай презентацию с заметками докладчика',[]);
  assert.equal(plan.notes,true);
  const deck=await makePowerPoint(plan,'# Раздел\n- Вопрос\n> Заметки: Слушатели: МЕТКА',{restore:s=>s.replace('МЕТКА','Секрет')},signal);
  const parts=await result({deck});
  assert.match(strFromU8(parts[note(1)]),/Слушатели: Секрет/);
  assert.doesNotMatch(strFromU8(parts[slide(1)]),/Слушатели|Секрет/);
  const fallback=await makePowerPoint(plan,'# Раздел\n- Вопрос',draft,signal);
  assert.match(strFromU8((await result({deck:fallback}))[note(1)]),/Вопрос/);
  for (const word of ['анотации','аннотации','текст для выступающего']) {
    assert.ok(slideRequest('Добавь '+word+' на слайде 2').notesOnly);
    assert.ok(deckPlan('Сделай презентацию, добавь '+word,[]).notes);
  }
});

test('actual slide order and title style transfer are handled on device, without a model',async()=>{
  const parts=await fixture();
  const key='ppt/presentation.xml';
  parts[key]=strToU8(strFromU8(parts[key]).replace(/(<p:sldId [^>]+\/>)(<p:sldId [^>]+\/>)/,'$2$1'));
  const outcome=await run({files:[file(parts)],task:'Сделай заголовок на первом слайде как на втором слайде'});
  const updated=await result(outcome);
  onlyChanged(parts,updated,slide(2));
  assert.match(strFromU8(updated[slide(2)]),/Второй раздел/);
  assert.doesNotMatch(strFromU8(updated[slide(2)]),/Закрытый раздел/);
});

test('ambiguous files, missing slide and unexpected model edits fail closed',async()=>{
  const source=file(await fixture());
  await assert.rejects(selectSlide('Измени слайд 2',[source,source],null,signal),/один файл/);
  await assert.rejects(selectSlide('Измени слайд 4',[source],null,signal),/вне диапазона/);
  for (const answer of ['[100] Ошибка','[1] Новый\n[1] Название','> Заметки: изменить','# Слайд\n- пример']) {
    await assert.rejects(run({files:[source],task:'Поправь кадр 2',analyze:async()=>answer}),/точные правки/);
  }
});

test('style transfer reads paragraph defaults and prefers an explicit new attachment',async()=>{
  const parts=await fixture();
  const xml=strFromU8(parts[slide(1)]);
  const doc=new DOMParser().parseFromString(xml,'application/xml');
  const run=doc.getElementsByTagName('a:r')[0];
  run.removeChild(run.getElementsByTagName('a:rPr')[0]);
  const defaultStyle=doc.createElementNS(run.namespaceURI,'a:defRPr');
  defaultStyle.setAttribute('sz','3300');
  const pPr=run.parentNode.getElementsByTagName('a:pPr')[0];
  pPr.appendChild(defaultStyle);
  parts[slide(1)]=strToU8(new XMLSerializer().serializeToString(doc));
  const updated=await result(await runChat());
  onlyChanged(parts,updated,slide(2));
  assert.match(strFromU8(updated[slide(2)]),/sz="3300"/);
  function runChat(){
    return privateChat({api(){assert.fail()},stage(){},run:{controller:new AbortController()},
      task:'На втором слайде сделай заголовок как на первом слайде',files:[file(parts)],
      previousDeck:{file:new Blob(['outdated'])}});
  }
});

test('edits across styled runs keep the surrounding labels intact and XML well formed',async()=>{
  const parts=await fixture();
  const src=strFromU8(parts[slide(2)]).replace('Второй раздел',
    'Второй </a:t></a:r><a:r><a:rPr b="1"/><a:t>раздел</a:t></a:r><a:r><a:t> проекта');
  parts[slide(2)]=strToU8(src);
  const updated=await result(await run({files:[file(parts)],task:'Обнови слайд 2',
    analyze:async()=>'[1] Второй этап проекта'}));
  const xml=strFromU8(updated[slide(2)]);
  assert.match(xml,/b="1"\/><a:t>этап<\/a:t>/);
  assert.match(xml,/Второй <\/a:t>/);
  assert.match(xml,/<a:t> проекта<\/a:t>/);
});
