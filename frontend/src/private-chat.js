import {unpack as nerWeights} from './ner-model.js';
import {strFromU8, unzipSync} from 'fflate';
import {clientRequest} from '../../extensions/desktop-client/src/api.mjs';
import {readPrivateText} from './private-text.js';
import {prepareParts, analyzeParts} from './private-chunks.js';
import {restorePrivate} from './private-restore.js';
import {presentationBrief} from './presentation-profiles.js';
import {deckPlan, deckInstruction, deckAnswer, makePowerPoint, copyPowerPoint} from './private-powerpoint.js';
import {openReview,proposeReview,buildReview,wantsReview} from './private-word.js';
import {wordReporter} from './private-word-audit.js';
import {selectSlide} from './private-slide.js';
import {pdfText} from './private-pdf.js';
import {readBinary} from './private-readers.js';
import {officeText,children} from './private-office.js';
import {readPollingEvents} from './stream.js';
import {routeFromEvent} from './route-status.js';
import {fileFormat, isPrivateFormat, PRIVATE_FILE_LABEL, PRIVATE_FILE_LIMIT_MIB} from './officeUpload.js';

const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const OFFICE_REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const post = body => ({method: 'POST', body: JSON.stringify(body)});

function parseWordXml(bytes) {
  const text = strFromU8(bytes);
  if (/<!DOCTYPE/i.test(text)) throw Error('Не поддерживается внешнее описание XML.');
  const xml = new DOMParser().parseFromString(text, 'application/xml');
  if (xml.getElementsByTagNameNS('*','parsererror').length) throw Error('Не удалось разобрать структуру DOCX.');
  return xml;
}

export async function documentText(file, {signal, stage, segmented=false} = {}) {
  validatePrivateFiles([file]);
  signal?.throwIfAborted();
  const format = fileFormat(file);
  const plain = ['txt','md','csv','tsv'].includes(format);
  const bytes = plain ? null : new Uint8Array(await file.arrayBuffer());
  signal?.throwIfAborted();
  let part;
  if (plain) {
    part = await readPrivateText(file,{signal,stage,segmented});
    if (part.blocks) return part;
  }
  else if (['docx','dotx'].includes(format)) {
    try { part = wordText(bytes); }
    catch (error) {
      if (error.message?.startsWith('Текст Word')) throw error;
      throw Error('Не удалось прочитать Word. Проверьте формат и защиту файла.');
    }
  }
  else if (format === 'pdf') part = await pdfText(bytes, {signal,stage});
  else if (['xlsx','xltx','pptx','ppsx','potx','odt','ott','fodt','ods','ots','fods','odp','otp','fodp'].includes(format))
    part = officeText(format,bytes);
  else part = await readBinary(format,bytes,{signal,stage});
  signal?.throwIfAborted();
  if (!plain && part.text.length > 10_000_000) throw Error('Извлечено больше 10 млн знаков из файла. Разделите документ.');
  // Protect visible destinations as well as hidden hyperlinks, including OCR text.
  const links = new Set(part.links);
  for (const url of part.text.match(/(?:https?:\/\/|mailto:)[^\s<>"`]+/gi) || []) links.add(url.replace(/\)$/, ''));
  return {text:part.text, links:[...links]};
}

function wordText(bytes) {
  let totalSize = 0;
  const parts = unzipSync(bytes, {filter: part => {
    if (!/^word\/(?:_rels\/)?(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml(?:\.rels)?$/.test(part.name)) return false;
    if (!Number.isSafeInteger(part.originalSize) || part.originalSize < 0 ||
        (!part.compression && part.size !== part.originalSize)) throw Error();
    totalSize += part.originalSize;
    if (totalSize > 64 * 1024 * 1024) throw Error('Текст Word превышает 64 МиБ распакованного XML. Разделите документ.');
    return true;
  }});
  if (!parts['word/document.xml']) throw Error('Текст Word отсутствует или превышает допустимый размер.');
  const links = new Set();
  const names = ['word/document.xml', ...Object.keys(parts).filter(name => /^word\/(?!document\.xml$)[^/]+\.xml$/.test(name)).sort()];
  const text = names.map(name => {
    const xml = parseWordXml(parts[name]);
    const relations = parts['word/_rels/' + name.split('/').pop() + '.rels'];
    const targets = new Map(relations ? Array.from(parseWordXml(relations).getElementsByTagNameNS('*', 'Relationship'))
      .filter(node => node.getAttribute('Type')?.endsWith('/hyperlink') && node.getAttribute('TargetMode') === 'External')
      .map(node => [node.getAttribute('Id'), node.getAttribute('Target')?.trim()]) : []);
    // A hyperlink can cover just the prefix of an email or URL. Keep adjacent
    // runs together and attach hidden targets only after the visible paragraph.
    const paragraphLinks = new Set();
    function readInline(node) {
      if (node.namespaceURI === WORD_NS) {
        if (node.localName === 't') return node.textContent;
        if (node.localName === 'tab') return '\t';
        if (node.localName === 'br' || node.localName === 'cr') return '\n';
        if (node.localName === 'p') return '';
        if (node.localName === 'hyperlink') {
          const label = children(node).map(readInline).join('');
          const target = targets.get(node.getAttributeNS(OFFICE_REL_NS, 'id'));
          if (!target) return label;
          links.add(target);
          paragraphLinks.add(target);
          return label;
        }
      }
      return children(node).map(readInline).join('');
    }
    return Array.from(xml.getElementsByTagNameNS(WORD_NS, 'p'), paragraph => {
      paragraphLinks.clear();
      const text = children(paragraph).map(readInline).join('');
      return text + [...paragraphLinks].filter(target => !text.includes(target))
        .map(target => ' (' + target + ')').join('');
    }).join('\n');
  }).filter(part => part.trim()).join('\n\n');
  return {text, links: [...links]};
}

export function validatePrivateFiles(files) {
  for (const file of files) {
    if (!isPrivateFormat(file) || typeof file.arrayBuffer !== 'function')
      throw Error('В приватном режиме прикрепите ' + PRIVATE_FILE_LABEL + '.');
    if (file.size > PRIVATE_FILE_LIMIT_MIB * 1024 * 1024) throw Error(`Размер документа превышает ${PRIVATE_FILE_LIMIT_MIB} МиБ.`);
  }
}

// Only the pinned private model gets originals. Never pass the draft to analysis.
export async function privateChat(options) {
  const audit = {failure:'input_error'};
  try {
    return await processPrivateChat(audit, options);
  } catch (error) {
    const cancelled = options.run.controller.signal.aborted || error?.name === 'AbortError';
    audit.word?.report(cancelled ? 'cancelled' : audit.failure);
    throw error;
  }
}

async function processPrivateChat(audit, {api, usePublishedNer=false, run, task, files, pinned, reviewMode, previousDeck, model, reasoning, routing, onRoute, localOnly=false, projectId, analyze, context='', protectedValues=[], onProtectedValues, parts, stage, connection, onConnectionChange, request = clientRequest(), poll = readPollingEvents}) {
  const {signal} = run.controller;
  if (pinned) {
    files = await pinned.open(signal);
    parts = pinned.parts;
  }
  validatePrivateFiles(files);
  // An unchanged pinned selection accompanies every private follow-up.
  // Continue from the finished copy unless the user requests the original.
  const sameSelection = pinned && previousDeck?.file && !/(?:исходн|оригинал)/i.test(task);
  const edit = reviewMode ? null : await selectSlide(task, sameSelection ? [] : files, previousDeck, signal);
  if (edit?.styleOnly) {
    stage('3/3 · Переношу оформление текста на устройстве');
    const deck = await copyPowerPoint(edit, edit.updates, signal);
    return {text:'Перенёс оформление ' + (edit.headOnly?'заголовка':'текста') + ' на слайд ' + edit.index + '. Остальные слайды сохранены.',deck,unusedValues:[]};
  }
  const reviewing=reviewMode ?? (!edit && !deckPlan(task,[]) && files.some(file=>fileFormat(file)==='docx') && wantsReview(task));
  if (reviewing) {
    audit.word = wordReporter(api, 'review');
    audit.word.report('started');
  }
  if (!routing && (!model || model.startsWith('demo:'))) throw Error('Выберите рабочую модель для анализа в настройках диалога.');
  stage('1/3 · Проверяю приватное подключение');
  const project = projectId ? {project_id:projectId} : {};
  const settings = localOnly ? {} : await api('/privacy/model'+(projectId?'?project_id='+projectId:''), {signal, cache: 'no-store'});
  signal.throwIfAborted();
  if (!localOnly && connection && (settings.connection !== connection.connection || settings.localModel !== connection.localModel || settings.localAddress !== connection.localAddress)) {
    onConnectionChange(settings);
    throw Error('Настройки обезличивания изменились. Проверьте подключение и повторите отправку.');
  }
  const server = !!settings.connection;
  if (server && !connection) throw Error('Проверьте подключение для обезличивания перед отправкой.');
  if (!localOnly && !server && (!settings.localModel || !settings.localAddress)) throw Error('В подключениях не выбрана модель для приватных процессов.');
  if(reviewing&&(files.length!==1||fileFormat(files[0])!=='docx'))throw Error('Для рецензирования оставьте прикреплённым один исходный DOCX.');
  const review=reviewing?await openReview(files[0],signal):null;
  const texts = edit ? [edit.text] : context.length ? ['Предыдущие сообщения\n', ...[context].flat()] : [];
  const extracted = [];
  const links = new Set();
  for (const [index,file] of (edit ? [] : files).entries()) {
    signal.throwIfAborted();
    const progress = label => stage('1/3 · ' + (files.length > 1 ? 'Файл '+(index+1)+' из '+files.length+' · ' : '') + label);
    if (!parts?.[index]) progress('Читаю на устройстве');
    const part = parts?.[index] ?? await documentText(file, {signal,stage:progress,segmented:true});
    if (!(part.blocks || [part.text]).some(text=>text.trim())) throw Error('Один из документов пуст.');
    extracted.push(part);
    if (texts.length) texts.push('\n\n');
    if (files.length>1) texts.push('Документ '+(index+1)+'\n');
    if (review) texts.push(review.body);
    else if (part.blocks) texts.push(...part.blocks);
    else texts.push(part.text.trim());
    for (const link of part.links) links.add(link);
  }
  signal.throwIfAborted();
  // Reuse only validated document annotations from this exact trusted connection.
  // Always detect the new question and generate a fresh set of replacement tokens.
  const plan = edit || review ? null : deckPlan(task, extracted);
  // Keep the entire private question allowance for the user's own text.
  if (plan) task = presentationBrief(task);
  const reuse = !edit && pinned && files.length && server && !context.length;
  const previous = reuse && pinned.annotations?.connection === settings.connection
    ? pinned.annotations.blocks : null;
  const blocks = new Map();
  const detect = server ? async text => {
    const isDocument = reuse && text !== task;
    if (isDocument && blocks.has(text)) return blocks.get(text);
    if (isDocument && previous?.has(text)) {
      blocks.set(text, previous.get(text));
      return previous.get(text);
    }
    const data = await api('/privacy/redact', {
      ...post({...project, connection: settings.connection, text}), signal, cache: 'no-store', redirect: 'error',
    });
    if (isDocument) blocks.set(text,data.entities);
    return data.entities;
  } : undefined;
  // Snapshot one version per request, including all chunks of all attachments.
  const release = usePublishedNer ? await api('/privacy/ner', {signal,cache:'no-store'}) : null;
  const ner = usePublishedNer ? nerWeights(release) : undefined;
  const name = 'aiagent NER' + (release?.weights ? ' v'+release.revision : '');
  const redactor = localOnly ? name : name + ' + ' + (settings.model || settings.localModel || 'браузер');
  const scheme = !review && !edit && !plan && /(?:нарисуй|построй|покажи|создай|сделай|составь|подготовь).{0,55}(?:схему|схемы)/iu.test(task)
    ? 'Для интерактивной схемы верни блок кода с меткой ```diagram и закрывающей строкой ```. Формат JSON '
      + '{"title":"Схема","nodes":[{"id":"a","label":"Клиент"},{"id":"b","label":"Сервис"}],"edges":[{"from":"a","to":"b","label":"Запрос"}]}. '
      + 'До 40 узлов и 80 связей, короткие подписи, id вида n1. Сохраняй метки обезличивания.\n' : '';
  const prepared = await prepareParts({
    request,settings,ner,task,fields:texts,review:!!review,links,protectedValues,localOnly,detect,signal,output:edit?.instruction ?? (scheme || deckInstruction(plan)),
    progress:label => stage('1/3 · Обезличивание · ' + redactor + ' · ' + label),
  });
  const {draft}=prepared;
  signal.throwIfAborted();
  if (!edit && pinned && files.length) {
    pinned.parts = extracted;
    pinned.annotations = reuse ? {connection:settings.connection,blocks} : undefined;
  }
  let receipt;
  async function runModel(message) {
    audit.failure = 'analysis_error';
    if (analyze) return analyze(message);
    let answer = '';
    // Wait for the ID even on Stop so that an already accepted job can be cancelled.
    const started = await api('/privacy/runs', post({model, message, ...project, ...(localOnly?{local_only:true}:{}), ...(routing ? {routing} : {}), ...(reasoning == null ? {} : {reasoning})}));
    receipt = started.routing;
    run.id = started.run_id;
    if (signal.aborted) {
      await api('/chat/runs/' + run.id + '/cancel', post({})).catch(() => {});
      signal.throwIfAborted();
    }
    if(receipt) onRoute?.(receipt);
    await poll(run.id, event => {
      const current = routeFromEvent(receipt, event);
      if (current && current!==receipt) {
        receipt = current;
        onRoute?.(receipt);
      }
      if (event.type === 'error') throw Error(event.error || 'Ошибка модели анализа.');
      if (event.type === 'cancelled') throw Error('Операция остановлена.');
      if (event.type === 'done') answer = event.content || '';
    }, signal);
    run.id = null;
    return answer;
  }
  const proposal=review ? await proposeReview(review,prepared,runModel,signal,stage) : null;
  const rawAnswer=proposal ? proposal.proof : await analyzeParts(prepared,runModel,signal,
    label=>stage('2/3 · '+(plan?'Презентация · ':'')+label+' · '+(routing?'Авто':model)));
  signal.throwIfAborted();
  const {text:answer, layouts} = plan ? deckAnswer(rawAnswer) : {text:rawAnswer};
  if (localOnly) stage('3/3 · Восстанавливаю данные в браузере');
  audit.failure = 'restore_error';
  const result = localOnly ? {text:draft.restore(answer)}
    : await restorePrivate({draft, answer, settings, api, request, project, signal, stage});
  signal.throwIfAborted();
  if (review) {
    audit.failure = 'build_error';
    stage('3/3 · Проверяю правки и собираю Word на устройстве');
    const {count,file,skipped}=await buildReview(review,proposal,draft,signal);
    const locations=[...new Set(skipped.filter(Boolean))];
    const warning=skipped.length ? 'Пропущено правок: '+skipped.length+
      (locations.length?' (абзацы '+locations.join(', ')+')':'')+
      '. Проверьте неоднозначные цитаты, пересечения и защищённые фрагменты.' : '';
    const status=count?'В копии Word отмечено правок: '+count+'. Оригинал сохранён без изменений.':
      'Копия Word не создана. '+(skipped.length?'Не удалось безопасно применить замены.':'Модель не предложила замен.');
    result.text=[status,warning,draft.restore(proposal.summary)].filter(Boolean).join('\n\n');
    if(file)result.review={file,count,ref:audit.word.ref};
    audit.word.report(file ? 'ready' : skipped.length ? 'all_skipped' : 'no_edits', count, skipped.length);
    audit.word = null;
  } else if (edit) {
    stage('3/3 · Обновляю слайд ' + edit.index + ' на устройстве');
    result.deck = await copyPowerPoint(edit, edit.apply(answer,draft), signal);
    result.text = 'Обновил слайд ' + edit.index + '. Остальные слайды сохранены.\n\n' + result.text;
  } else if (plan) {
    stage('3/3 · Собираю PowerPoint на устройстве');
    result.deck = await makePowerPoint(plan, answer, draft, signal, layouts);
    signal.throwIfAborted();
  }
  // Temporary chat re-masks previous turns, including hidden Word links.
  if (onProtectedValues) onProtectedValues(draft.protectedValues());
  return {...result, unusedValues:draft.unusedValues(answer), ...(receipt ? {routing:receipt} : {})};
}
