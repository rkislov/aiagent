import React, {useEffect, useRef, useState} from 'react';
import {ExternalLink} from 'lucide-react';
import {id as extensionId} from '../../extensions/chrome-kad/identity.json';
import {MAX_ACT_TEXT, MAX_PDF, parseCourtUrl} from '../../extensions/chrome-kad/court.mjs';

const messages = {
  connecting: 'Подключаю расширение Chrome…',
  opened: 'Вкладка КАД открыта. Если появилась проверка, пройдите её в Chrome.',
  manual: 'Если КАД запросил проверку браузера, пройдите её в открытой вкладке. aiagent продолжит после открытия акта.',
  reading: 'Получаю PDF из Chrome…',
  reading_tab: 'Читаю страницы открытого акта в Chrome…',
  ready: 'PDF получен. Его можно включить в подборку.',
  opening_act: 'Открываю акт во вкладке Chrome…',
  select_text: 'В открытом акте выделите текст и выберите в меню Chrome «Передать текст акта в aiagent».',
  text_ready: 'Текст акта получен из Chrome.',
};

function browserFile(result) {
  const document = parseCourtUrl(result.url);
  if (document?.kind !== 'pdf' || typeof result.data !== 'string' || result.data.length > Math.ceil(MAX_PDF / 3) * 4) {
    throw new Error('Расширение вернуло некорректный акт.');
  }
  const bytes = Uint8Array.from(atob(result.data), char => char.charCodeAt(0));
  const filename = document.name.slice(0, -4).slice(0, 170) + '.pdf';
  return {file: new File([bytes], filename, {type: 'application/pdf'}), url: document.url};
}

export default function KadChrome({busy, onFile, request, onCancel}) {
  const [url, setUrl] = useState('');
  const [state, setState] = useState({});
  const connection = useRef(null);
  const heartbeat = useRef(null);
  const loaded = useRef(onFile);
  loaded.current = onFile;

  function disconnect() {
    clearInterval(heartbeat.current);
    const port = connection.current;
    connection.current = null;
    port?.disconnect();
  }

  useEffect(() => {
    if (request) open(request.url);
    return disconnect;
  }, [request]);

  function acceptText(source, text, pages) {
    const act = parseCourtUrl(source);
    if (act?.kind !== 'pdf' || typeof text !== 'string' || text.trim().length < 30 || text.length > MAX_ACT_TEXT) {
      throw new Error('В тексте акта должно быть от 30 до 300 000 знаков.');
    }
    setState({status: 'text_ready'});
    loaded.current({url: act.url, text, pages});
  }

  function open(source) {
    if (!parseCourtUrl(source)) {
      setState({status: 'error', error: 'Введите HTTPS-ссылку на карточку дела или PDF акта КАД.'});
      return;
    }
    const runtime = globalThis.chrome?.runtime;
    if (!runtime?.connect) {
      setState({status: 'error', error: 'Установите расширение aiagent в Google Chrome и обновите страницу.'});
      return;
    }
    disconnect();
    setState({status: 'connecting'});
    try {
      const port = runtime.connect(extensionId, {name: 'aiagent-kad-v1'});
      connection.current = port;
      heartbeat.current = setInterval(() => port.postMessage({type: 'ping'}), 12000);
      let done = false;
      port.onDisconnect.addListener(() => {
        if (connection.current !== port) return;
        connection.current = null;
        clearInterval(heartbeat.current);
        if (!done) setState({status: 'error', error: 'Связь с расширением прервана. Проверьте, что оно включено в Chrome.'});
      });
      port.onMessage.addListener(result => {
        if (connection.current !== port) return;
        if (result.status === 'connected') {
          port.postMessage({type: 'open', url: source});
          return;
        }
        try {
          if (result.status === 'ready') {
            done = true;
            loaded.current(browserFile(result));
            setState({status: 'ready'});
            disconnect();
          } else if (result.status === 'text_ready') {
            acceptText(result.url, result.text, result.pages);
            done = true;
            disconnect();
          } else if (result.status === 'choose' && request && result.candidates.length === 1) {
            port.postMessage({type: 'select', url: result.candidates[0].url});
          } else if (result.status === 'choose' && request?.actDate) {
            const matches = result.candidates.filter(item => parseCourtUrl(item.url)?.name.includes(`_${request.actDate}_`));
            if (matches.length === 1) port.postMessage({type: 'select', url: matches[0].url});
            else setState(result);
          } else {
            setState(result);
          }
        } catch (failure) {
          setState({status: 'error', error: failure.message});
        }
      });
    } catch {
      setState({status: 'error', error: 'Не удалось связаться с расширением Chrome.'});
    }
  }

  function pasteText(event) {
    event.preventDefault();
    try {
      acceptText(state.url, event.clipboardData.getData('text/plain'));
      disconnect();
    } catch (failure) {
      setState({...state, error: failure.message});
    }
  }

  const progress = <>
    <div className="button-row">
      {connection.current && ['manual', 'error'].includes(state.status) &&
        <button type="button" className="button secondary" disabled={busy}
          onClick={() => connection.current?.postMessage({type: 'retry'})}>Повторить чтение</button>}
      {connection.current && state.status === 'select_text' &&
        <button type="button" className="button secondary" onClick={() => connection.current?.postMessage({type: 'focus'})}>
          <ExternalLink size={16}/>К открытому акту
        </button>}
      {connection.current && state.setup &&
        <button type="button" className="button secondary" onClick={() => connection.current?.postMessage({type: 'setup'})}>
          Настроить автоматическое чтение на Mac
        </button>}
      {request && <button type="button" className="button secondary" onClick={onCancel}>Отменить</button>}
    </div>
    {state.setup ? <p role="status">Для автоматического чтения нужно один раз подключить помощник macOS.</p> :
      messages[state.status] && <p role="status">{messages[state.status]}</p>}
    {state.error && <p role="alert" className="quick-action-error">{state.error}</p>}
    {state.status === 'select_text' && <details>
      <summary>Передать текст вручную</summary>
      {state.setup && <p>{messages.select_text}</p>}
      <textarea aria-label="Вставить текст открытого акта" placeholder="Скопируйте текст в Chrome и вставьте сюда"
        value="" rows={2} onChange={() => {}} onPaste={pasteText}/>
    </details>}
    {state.status === 'choose' && <div className="grid gap-2">
      <strong>Выберите акт из открытого дела</strong>
      {state.candidates.map(item => <button type="button" className="button secondary justify-start" key={item.url} disabled={busy}
        onClick={() => connection.current?.postMessage({type: 'select', url: item.url})}>{item.title}</button>)}
    </div>}
  </>;
  if (request) return <section className="floating-tile rounded-xl border p-3 mx-auto my-2 max-w-3xl" aria-label="Чтение акта КАД">
    <strong>Чтение акта КАД</strong>
    <p className="muted text-sm">{request.text}</p>
    {progress}
  </section>;
  return <details>
    <summary>Открыть КАД через Chrome</summary>
    <a className="button secondary" href="/static/aiagent-chrome-kad.zip" download>Скачать расширение Chrome</a>
    <label>Ссылка на карточку дела или PDF акта
      <input value={url} onChange={event => setUrl(event.target.value)} placeholder="https://kad.arbitr.ru/Card/…"/>
    </label>
    <button type="button" className="button secondary" disabled={busy || !url.trim() || state.status === 'reading'}
      onClick={() => open(url.trim())}><ExternalLink size={16}/>Открыть вкладку КАД</button>
    {progress}
  </details>;
}
