import {strFromU8, unzipSync} from 'fflate';
import {clientRequest} from '../../extensions/desktop-client/src/api.mjs';
import {prepare} from '../../extensions/desktop-client/src/privacy.mjs';
import {restorePrivate} from './private-restore.js';
import {pdfText} from './private-pdf.js';
import {readBinary} from './private-readers.js';
import {officeText} from './private-office.js';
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
  if (xml.querySelector('parsererror')) throw Error('Не удалось разобрать структуру DOCX.');
  return xml;
}

// Match the server's text reader without rendering Markdown or loading references.
function decodeText(buffer) {
  const bytes = new Uint8Array(buffer);
  const encoding = bytes[0]===0xff && bytes[1]===0xfe ? 'utf-16le'
    : bytes[0]===0xfe && bytes[1]===0xff ? 'utf-16be' : 'utf-8';
  let text;
  try {
    text = new TextDecoder(encoding, {fatal:true}).decode(bytes);
  } catch {
    // 0x98 is undefined in Windows-1251 but some browsers silently accept it.
    if (encoding !== 'utf-8' || bytes.includes(0x98)) throw Error('Не удалось определить кодировку. Сохраните файл в UTF-8.');
    text = new TextDecoder('windows-1251', {fatal:true}).decode(bytes);
  }
  if (/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(text)) throw Error('Файл содержит двоичные данные вместо текста.');
  return text;
}

export async function documentText(file, {signal, stage} = {}) {
  validatePrivateFiles([file]);
  signal?.throwIfAborted();
  const format = fileFormat(file);
  const bytes = new Uint8Array(await file.arrayBuffer());
  signal?.throwIfAborted();
  let part;
  if (['txt','md','csv','tsv'].includes(format)) part = {text:decodeText(bytes.buffer), links:[]};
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
  if (part.text.length > 100000) throw Error('Общий объём документов превышает 100 000 знаков.');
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
    if (totalSize > 12 * 1024 * 1024) throw Error('Текст Word превышает допустимый размер.');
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
          const label = Array.from(node.children, readInline).join('');
          const target = targets.get(node.getAttributeNS(OFFICE_REL_NS, 'id'));
          if (!target) return label;
          links.add(target);
          paragraphLinks.add(target);
          return label;
        }
      }
      return Array.from(node.children, readInline).join('');
    }
    return Array.from(xml.getElementsByTagNameNS(WORD_NS, 'p'), paragraph => {
      paragraphLinks.clear();
      const text = Array.from(paragraph.children, readInline).join('');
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
export async function privateChat({api, run, task, files, pinned, model, reasoning, routing, onRoute, localOnly=false, projectId, analyze, context='', protectedValues=[], onProtectedValues, parts, stage, connection, onConnectionChange, request = clientRequest(), poll = readPollingEvents}) {
  const {signal} = run.controller;
  if (pinned) {
    files = await pinned.open(signal);
    parts = pinned.parts;
  }
  validatePrivateFiles(files);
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
  const texts = context ? ['Предыдущие сообщения\n'+context] : [];
  const extracted = [];
  let total = texts[0]?.length || 0;
  const links = new Set();
  for (const [index,file] of files.entries()) {
    signal.throwIfAborted();
    const progress = label => stage('1/3 · ' + (files.length > 1 ? 'Файл '+(index+1)+' из '+files.length+' · ' : '') + label);
    if (!parts?.[index]) progress('Читаю на устройстве');
    const part = parts?.[index] ?? await documentText(file, {signal,stage:progress});
    if (!part.text.trim()) throw Error('Один из документов пуст.');
    extracted.push(part);
    texts.push((files.length > 1 ? 'Документ ' + (texts.length + 1) + '\n' : '') + part.text.trim());
    total += texts.at(-1).length + (texts.length>1 ? 2 : 0);
    if (total > 100000) throw Error('Общий объём документов превышает 100 000 знаков.');
    for (const link of part.links) links.add(link);
  }
  signal.throwIfAborted();
  // Reuse only validated document annotations from this exact trusted connection.
  // Always detect the new question and generate a fresh set of replacement tokens.
  const reuse = pinned && files.length && server && !context;
  const previous = reuse && pinned.annotations?.connection === settings.connection
    ? pinned.annotations.blocks : null;
  const blocks = new Map();
  const detect = localOnly ? async () => [] : server ? async text => {
    const isDocument = reuse && text !== task;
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
  const redactor = settings.model || settings.localModel || 'браузер';
  const draft = await prepare(request, settings, {
    task, document:texts.join('\n\n'), linkTargets:[...links], protectedValues, allowTextOnly:true, trustedFirst:!localOnly,
  }, signal, label => stage('1/3 · Обезличивание · ' + redactor + ' · ' + label), detect);
  signal.throwIfAborted();
  if (draft.preview().unmatched) throw Error('Не удалось точно сопоставить все замены. Анализ не запущен. Уточните текст или смените модель обезличивания.');
  const {message} = draft.payload();
  if (pinned && files.length) {
    pinned.parts = extracted;
    pinned.annotations = reuse ? {connection:settings.connection,blocks} : undefined;
  }
  stage('2/3 · Анализ обезличенного текста · ' + (routing ? 'Авто' : model));
  let answer = '', receipt;
  if (analyze) {
    answer = await analyze(message);
  } else {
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
  }
  signal.throwIfAborted();
  if (!answer.trim()) throw Error('Модель завершила запуск без ответа.');
  if (localOnly) stage('3/3 · Восстанавливаю данные в браузере');
  const result = localOnly ? {text:draft.restore(answer)}
    : await restorePrivate({draft, answer, settings, api, request, project, signal, stage});
  signal.throwIfAborted();
  // Temporary chat re-masks previous turns, including hidden Word links.
  if (onProtectedValues) onProtectedValues(draft.protectedValues());
  return {...result, unusedValues:draft.unusedValues(answer), ...(receipt ? {routing:receipt} : {})};
}
