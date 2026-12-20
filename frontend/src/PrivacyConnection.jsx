import React, {useEffect, useState} from 'react';
import {LockKeyhole} from 'lucide-react';
import {clientRequest, endpoint, localModels, verifyLocal} from '../../extensions/desktop-client/src/api.mjs';

const request = clientRequest();

function localAddress(entry) {
  if (entry.type !== 'ollama') return null;
  try {
    return endpoint(entry.base_url.replace('://localhost', '://127.0.0.1'), true);
  } catch {
    return null;
  }
}

export default function PrivacyConnection({entry, name, models, setSettings}) {
  const address = localAddress(entry);
  const enabled = entry.privacy_model != null;
  const browser = address && !entry.privacy_server;
  const preferred = models.includes(entry.privacy_model) ? entry.privacy_model : models[0] || '';
  const supported = ['openai', 'anthropic', 'ollama'].includes(entry.type);
  const [choices, setChoices] = useState([]);
  const [status, setStatus] = useState('');
  function select(model, server = !!entry.privacy_server) {
    setSettings(current => ({
      ...current, providers: Object.fromEntries(Object.entries(current.providers).map(([id, provider]) =>
        [id, {...provider, privacy_model: id === name ? model : null, privacy_server: id === name && model != null && server}]))
    }));
  }
  useEffect(() => {
    if (!enabled || !browser) return;
    const controller = new AbortController();
    localModels(request, {localAddress: address}, controller.signal).then(setChoices).catch(() => {});
    return () => controller.abort();
  }, [enabled, address, browser]);
  useEffect(() => setStatus(''), [address, entry.privacy_model]);
  async function check() {
    setStatus('Проверяю…');
    try {
      await verifyLocal(request, {localAddress: address, localModel: entry.privacy_model});
      setStatus('Модель доступна на этом компьютере.');
    } catch (error) {
      setStatus(error.message);
    }
  }
  if (!supported) return null;
  return <div className="privacy-setting">
    <label className="checkbox-label"><input type="checkbox" checked={enabled} disabled={!enabled && !address && !models.length}
      onChange={event => select(event.target.checked ? preferred : null)}/>
      <LockKeyhole size={15}/>Для приватных процессов</label>
    {enabled && <small>В браузере также работает aiagent NER. Он ищет имена, названия компаний, проектов и другие чувствительные данные.</small>}
    {enabled && address && <label>Где запущена Ollama
      <select value={browser ? 'browser' : 'server'} onChange={event => select(preferred, event.target.value === 'server')}>
        <option value="browser">На компьютере пользователя</option>
        <option value="server">На сервере aiagent</option>
      </select>
    </label>}
    {browser ? <small>Модель обезличивает текст и восстанавливает данные в ответе на компьютере пользователя.</small>
      : <small>{!models.length ? 'Сначала добавьте текстовую модель. ' : ''}
        Доверенная модель получит исходный текст через aiagent. После анализа она восстановит значения по меткам в ответе.</small>}
    {enabled && !browser && <label>Модель для обезличивания и восстановления
      <select value={entry.privacy_model} onChange={event => select(event.target.value)}>
        {!models.includes(entry.privacy_model) && <option value={entry.privacy_model} disabled>Выберите модель</option>}
        {models.map(model => <option key={model} value={model}>{model}</option>)}
      </select>
    </label>}
    {enabled && browser && <>
      <label>Модель для обезличивания и восстановления<input list="privacy-models" value={entry.privacy_model}
        onChange={event => select(event.target.value)} placeholder="llama3.1:8b"/></label>
      <datalist id="privacy-models">{[...new Set([...choices, ...entry.models])].map(model => <option key={model} value={model}/>)}</datalist>
      <div className="button-row"><button type="button" className="button secondary" onClick={check}
        disabled={!address || !entry.privacy_model}>Проверить на этом компьютере</button>
        <small role="status">{status}</small></div>
      <small>Для доступа из браузера задайте OLLAMA_ORIGINS={location.origin} и перезапустите Ollama.</small>
    </>}
  </div>;
}
