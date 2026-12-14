import React, {useEffect, useRef, useState} from 'react';
import {FileDown, FileLock2, LockKeyhole, RotateCcw, Upload} from 'lucide-react';
import {strFromU8, unzipSync, zipSync} from 'fflate';
import {clientRequest, DEFAULT_SETTINGS, endpoint, localModels} from '../../extensions/desktop-client/src/api.mjs';
import {prepare} from '../../extensions/desktop-client/src/privacy.mjs';
import {exportWord} from '../../extensions/desktop-client/src/word-export.mjs';
import Progress from './Progress';
import {readPollingEvents} from './stream';

const STORAGE = 'aiagent-privacy-ollama';
const request = clientRequest();
const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const OFFICE_REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const post = (body, options) => ({method: 'POST', body: JSON.stringify(body), ...options});

function parseWordXml(bytes) {
  const text = strFromU8(bytes);
  if (/<!DOCTYPE/i.test(text)) throw Error('Не поддерживается внешнее описание XML.');
  const xml = new DOMParser().parseFromString(text, 'application/xml');
  if (xml.querySelector('parsererror')) throw Error('Не удалось разобрать структуру DOCX.');
  return xml;
}

function localSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE));
    return {...DEFAULT_SETTINGS, ...saved};
  } catch {
    return DEFAULT_SETTINGS;
  }
}

async function documentText(file) {
  if (file.size > 30 * 1024 * 1024) throw Error('Размер документа превышает 30 МиБ.');
  if (/\.txt$/i.test(file.name)) return {text: new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer()), links: []};
  if (!/\.docx$/i.test(file.name)) throw Error('Откройте TXT или DOCX.');
  let totalSize = 0;
  const parts = unzipSync(new Uint8Array(await file.arrayBuffer()), {filter: part => {
    if (!/^word\/(?:_rels\/)?(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml(?:\.rels)?$/.test(part.name)) return false;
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
          return label.includes(target) ? label : label + ' (' + target + ')';
        }
      }
      return Array.from(node.children, readInline).join('');
    }
    return Array.from(xml.getElementsByTagNameNS(WORD_NS, 'p'), paragraph =>
      Array.from(paragraph.children, readInline).join('')).join('\n');
  }).filter(part => part.trim()).join('\n\n');
  return {text, links: [...links]};
}

export default function PrivacyWorkflow({api, models, defaultModel, notify}) {
  const [settings, setSettings] = useState(localSettings);
  const [localChoices, setLocalChoices] = useState([]);
  const [source, setSource] = useState('');
  const [linkTargets, setLinkTargets] = useState([]);
  const [task, setTask] = useState('Проанализируй документ. Выдели существенные условия, риски и вопросы для уточнения.');
  const [draft, setDraft] = useState(null);
  const [fragment, setFragment] = useState('');
  const [checked, setChecked] = useState(false);
  const [model, setModel] = useState(defaultModel || '');
  const [reply, setReply] = useState('');
  const [result, setResult] = useState('');
  const [includeUnused, setIncludeUnused] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const operation = useRef(null);
  const inputRef = useRef(null);
  const available = models.filter(item => !item.startsWith('demo:'));
  const selected = available.includes(model) ? model : available[0] || '';

  function stop() {
    const current = operation.current;
    if (!current) return;
    current.controller.abort();
    if (current.run) api('/chat/runs/' + current.run + '/cancel', post({})).catch(() => {});
  }

  useEffect(() => stop, []);

  async function act(label, fn) {
    if (operation.current) return;
    const current = {controller: new AbortController()};
    operation.current = current;
    setError('');
    setBusy(label);
    try {
      await fn(current);
    } catch (failure) {
      setError(current.controller.signal.aborted ? 'Операция остановлена.' : failure.message);
    } finally {
      if (operation.current === current) {
        operation.current = null;
        setBusy('');
      }
    }
  }

  function resetPreview() {
    setDraft(null);
    setChecked(false);
    setReply('');
    setResult('');
    setIncludeUnused(false);
  }

  function remember() {
    const localAddress = endpoint(settings.localAddress, true);
    const localModel = settings.localModel.trim();
    localStorage.setItem(STORAGE, JSON.stringify({localAddress, localModel}));
  }

  function checkLocal() {
    act('Проверяю подключение к Ollama…', async ({controller}) => {
      remember();
      const names = await localModels(request, settings, controller.signal);
      setLocalChoices(names);
      notify(names.length ? 'Локальная Ollama отвечает. Выберите модель.' : 'Ollama отвечает. Установите локальную текстовую модель.');
    });
  }

  function importFiles(files) {
    if (!files.length) return;
    act('Читаю документы в браузере…', async ({controller}) => {
      if (files.length > 12) throw Error('Добавьте до 12 файлов за один раз.');
      const contents = [];
      const links = new Set();
      for (const file of files) {
        controller.signal.throwIfAborted();
        const document = await documentText(file);
        if (!document.text.trim()) throw Error('Один из документов пуст.');
        contents.push(document.text.trim());
        for (const link of document.links) links.add(link);
      }
      controller.signal.throwIfAborted();
      const combined = contents.length > 1 ? contents.map((text, index) => 'Документ ' + (index + 1) + '\n' + text).join('\n\n') : contents[0];
      if (combined.length > 100_000) throw Error('Общий объём документов превышает 100 000 знаков.');
      setSource(combined);
      setLinkTargets([...links]);
      resetPreview();
    });
  }

  function preview() {
    act('Готовлю замены…', async ({controller}) => {
      remember();
      resetPreview();
      const prepared = await prepare(request, settings, {task, document: source, linkTargets}, controller.signal, setBusy);
      controller.signal.throwIfAborted();
      setDraft(prepared);
    });
  }

  function conceal(event) {
    event.preventDefault();
    try {
      draft.conceal(fragment);
      setFragment('');
      setChecked(false);
      setResult('');
      setReply('');
      setError('');
    } catch (failure) {
      setError(failure.message);
    }
  }

  function process() {
    act('Обрабатываю обезличенный текст…', async current => {
      if (!draft || !checked || !selected) throw Error('Проверьте замены и выберите модель.');
      const {message} = draft.payload();
      const started = await api('/privacy/runs', post({model: selected, message}));
      current.run = started.run_id;
      if (current.controller.signal.aborted) {
        await api('/chat/runs/' + current.run + '/cancel', post({})).catch(() => {});
        return;
      }
      let answer = '';
      await readPollingEvents(current.run, event => {
        if (event.type === 'error') throw Error(event.error || 'Модель завершила работу с ошибкой.');
        if (event.type === 'cancelled') throw Error('Операция остановлена.');
        if (event.type === 'done') answer = event.content || '';
      }, current.controller.signal);
      if (!answer.trim()) throw Error('Модель завершила запуск без ответа.');
      setReply(answer);
      setResult(draft.restore(answer));
    });
  }

  function restore() {
    try {
      setResult(draft.restore(reply));
      setError('');
    } catch (failure) {
      setResult('');
      setError(failure.message);
    }
  }

  function downloadWord() {
    try {
      const appendix = includeUnused && unusedValues.length
        ? '\n\nЗначения, не использованные в анализе\n\n' + unusedValues.join('\n')
        : '';
      const bytes = exportWord(result + appendix, zipSync);
      const url = URL.createObjectURL(new Blob([bytes], {
        type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'aiagent — анализ документа.docx';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setError('Не удалось сформировать Word.');
    }
  }

  const prepared = draft?.preview();
  const unusedValues = result ? draft.unusedValues(reply) : [];
  return <div className="workspace-page privacy-page">
    <div className="page-heading"><div><h1>Приватные процессы</h1>
      <p>Локальная разметка документов и восстановление данных в браузере.</p>
    </div><button className="button secondary" disabled={!!busy} onClick={() => {setSource(''); setLinkTargets([]); resetPreview(); setError('');}}>
      <RotateCcw size={16}/>Новый процесс</button></div>
    {busy && <div className="button-row" role="status"><Progress label={busy}/>
      <button className="button secondary" onClick={stop}>Остановить</button></div>}
    {error && <p className="account-editor-error" role="alert">{error}</p>}
    <section className="panel floating-tile privacy-tile">
      <div className="panel-heading"><LockKeyhole size={18}/><h2>Локальная модель обезличивания</h2></div>
      <div className="privacy-fields">
        <label>Адрес Ollama на этом компьютере<input value={settings.localAddress} disabled={!!busy}
          onChange={event => {setSettings({...settings, localAddress: event.target.value}); setLocalChoices([]); resetPreview();}}/></label>
        <label>Модель разметки<input value={settings.localModel} list="privacy-local-models" disabled={!!busy}
          onChange={event => {setSettings({...settings, localModel: event.target.value}); resetPreview();}}/>
          <datalist id="privacy-local-models">{localChoices.map(name => <option value={name} key={name}/>)}</datalist></label>
      </div>
      <details className="privacy-help"><summary>Как подключить Ollama</summary><p>
        Запустите локальную Ollama и укажите <code>OLLAMA_ORIGINS={location.origin}</code> в настройках её процесса.
        Если браузер запросит доступ к локальным приложениям, разрешите его для этого сайта.
      </p></details>
      <button className="button secondary" onClick={checkLocal} disabled={!!busy}>Проверить и сохранить подключение</button>
    </section>
    <section className="panel floating-tile privacy-tile">
      <div className="panel-heading"><FileLock2 size={18}/><h2>Документы и задача</h2></div>
      <div className="privacy-drop" onDragOver={event => event.preventDefault()} onDrop={event => {
        event.preventDefault();
        if (!busy) importFiles(Array.from(event.dataTransfer.files));
      }}>
        <span>Перетащите TXT или DOCX</span>
        <button className="button secondary" disabled={!!busy} onClick={() => inputRef.current.click()}><Upload size={16}/>Выбрать файлы</button>
        <input ref={inputRef} type="file" accept=".txt,.docx" multiple hidden onChange={event => {
          importFiles(Array.from(event.target.files));
          event.target.value = '';
        }}/>
      </div>
      <label>Текст документов<textarea rows={7} maxLength={100000} disabled={!!busy} value={source}
        onChange={event => {setSource(event.target.value); resetPreview();}}/></label>
      <label>Задача<textarea rows={3} maxLength={4000} disabled={!!busy} value={task}
        onChange={event => {setTask(event.target.value); resetPreview();}}/></label>
      <button className="button primary" disabled={!!busy || !source.trim() || !task.trim()} onClick={preview}>Подготовить замены</button>
    </section>
    {prepared && <section className="panel floating-tile privacy-tile">
      <h2>Проверка замен</h2>
      <p>Замен: {prepared.count}{prepared.unmatched > 0 && '. Предложения без точного совпадения: ' + prepared.unmatched + '. Проверьте текст вручную.'}</p>
      <label>Подготовленная задача<pre className="privacy-text">{prepared.task}</pre></label>
      <label>Подготовленные документы<pre className="privacy-text">{prepared.document}</pre></label>
      <form className="button-row privacy-conceal" onSubmit={conceal}>
        <input aria-label="Фрагмент для замены" placeholder="Дополнительный фрагмент для замены" maxLength={2000}
          value={fragment} onChange={event => setFragment(event.target.value)} disabled={!!busy} required/>
        <button className="button secondary" disabled={!!busy || !fragment.trim()}>Заменить</button>
      </form>
      <label>Модель для обработки<select value={selected} onChange={event => setModel(event.target.value)} disabled={!!busy}>
        {!available.length && <option value="">Подключите модель в aiagent</option>}
        {available.map(name => <option key={name}>{name}</option>)}
      </select></label>
      <label className="checkbox-label"><input type="checkbox" checked={checked} disabled={!!busy}
        onChange={event => setChecked(event.target.checked)}/>Я проверил задачу и документы перед отправкой</label>
      <button className="button primary" disabled={!!busy || !checked || !selected} onClick={process}>Отправить обезличенный текст</button>
    </section>}
    {prepared && <section className="panel floating-tile privacy-tile">
      <h2>Восстановление данных</h2>
      <label>Ответ с метками<textarea rows={5} value={reply} maxLength={400000} disabled={!!busy}
        onChange={event => {setReply(event.target.value); setResult('');}}/></label>
      <button className="button secondary" disabled={!!busy || !reply.trim()} onClick={restore}>Восстановить в браузере</button>
      {result && <><pre className="privacy-text">{result}</pre>
        {unusedValues.length > 0 && <label className="checkbox-label"><input type="checkbox" checked={includeUnused} disabled={!!busy}
          onChange={event => setIncludeUnused(event.target.checked)}/>Включить в Word значения, не использованные в анализе</label>}
        <div className="button-row">
        <button className="button primary" disabled={!!busy} onClick={downloadWord}><FileDown size={16}/>Скачать Word</button>
        <button className="button secondary" disabled={!!busy} onClick={async () => {
        try {await navigator.clipboard.writeText(result); notify('Результат скопирован');}
        catch {setError('Не удалось скопировать результат.');}
      }}>Скопировать результат</button></div></>}
    </section>}
  </div>;
}
