import React, {useEffect, useRef, useState} from 'react';
import {ExternalLink} from 'lucide-react';
import {id as extensionId} from '../../extensions/chrome-kad/identity.json';

const statusText = {
  connecting: 'Подключаю расширение Chrome…',
  permission: 'Разрешите доступ к страницам ГАРАНТа в настройках расширения.',
  opening: 'Открываю ГАРАНТ в Chrome…',
  login: 'Войдите в ГАРАНТ в открытой вкладке. Поиск продолжится после входа.',
  reading: 'Читаю страницу ГАРАНТа…',
  search_manual: 'Выполните показанный запрос в строке поиска ГАРАНТа. Результаты поступят в aiagent.',
  fragment: 'Откройте нужную статью или фрагмент на вкладке ГАРАНТа.',
  site: 'Вернитесь во вкладке Chrome к интернет-версии ГАРАНТа.',
  expired: 'Время чтения истекло. Попробуйте ещё раз.',
  error: 'Chrome не смог прочитать ГАРАНТ. Проверьте вкладку и версию расширения.',
};

export default function GarantChrome({request, onResult, label = 'Выполнить в Chrome'}) {
  const [status, setStatus] = useState('');
  const [message, setMessage] = useState('');
  const portRef = useRef(null);
  const heartbeat = useRef(null);
  const accept = useRef(onResult);
  accept.current = onResult;

  function disconnect() {
    clearInterval(heartbeat.current);
    const port = portRef.current;
    portRef.current = null;
    port?.disconnect();
  }

  useEffect(() => disconnect, []);

  function open() {
    disconnect();
    setMessage('');
    if (!globalThis.chrome?.runtime?.connect) {
      setStatus('extension');
      setMessage('Установите расширение aiagent в Chrome и обновите страницу.');
      return;
    }
    setStatus('connecting');
    let port;
    try {port = chrome.runtime.connect(extensionId, {name: 'aiagent-garant-v1'});}
    catch {
      setStatus('extension');
      setMessage('Chrome не нашёл обновлённое расширение aiagent.');
      return;
    }
    portRef.current = port;
    heartbeat.current = setInterval(() => port.postMessage({type: 'ping'}), 12000);
    port.onDisconnect.addListener(() => {
      void chrome.runtime.lastError;
      if (portRef.current !== port) return;
      portRef.current = null;
      clearInterval(heartbeat.current);
      setStatus('extension');
      setMessage('Связь с расширением прервана. Обновите расширение aiagent в Chrome.');
    });
    port.onMessage.addListener(async event => {
      if (portRef.current !== port) return;
      if (event.status === 'connected') {
        port.postMessage({type: 'open', request});
      } else if (event.status === 'ready') {
        disconnect();
        setStatus('received');
        try {
          await accept.current(event.result);
          setMessage('Доступ подтверждён. Получено из ГАРАНТа · ' + event.result.documents.length);
        } catch (error) {
          setStatus('error');
          setMessage(error.message);
        }
      } else {
        if (['error', 'expired'].includes(event.status)) disconnect();
        setStatus(event.status);
      }
    });
  }

  const available = ['', 'extension', 'error', 'expired', 'permission', 'received'].includes(status);
  return <div className="source-result">
    <div className="button-row source-actions">
      {available && <button className="button secondary" type="button" onClick={open}>
        <ExternalLink size={16}/>{label}
      </button>}
      {status === 'permission' && <button className="button secondary" type="button"
        onClick={() => portRef.current?.postMessage({type: 'setup'})}>Настройки расширения</button>}
      {['login', 'site', 'search_manual', 'fragment', 'reading'].includes(status) &&
        <button className="button secondary" type="button" onClick={() => {
          if (status === 'search_manual') portRef.current?.postMessage({type: 'read'});
          portRef.current?.postMessage({type: 'focus'});
        }}>К вкладке ГАРАНТа</button>}
      {status === 'extension' && <a className="button secondary" href="/static/aiagent-chrome-kad.zip" download>Скачать расширение Chrome</a>}
    </div>
    {(message || statusText[status]) && <p role="status">{message || statusText[status]}</p>}
  </div>;
}
