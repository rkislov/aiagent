import React, {useEffect, useState} from 'react';
import {LockKeyhole} from 'lucide-react';
import {clientRequest, endpoint, localModels, verifyLocal} from '../../extensions/desktop-client/src/api.mjs';

const request = clientRequest();

function localAddress(entry) {
  try {
    return endpoint(entry.base_url.replace('://localhost', '://127.0.0.1'), true);
  } catch {
    return null;
  }
}

export default function PrivacyConnection({entry, name, setSettings}) {
  const address = localAddress(entry);
  const enabled = entry.privacy_model != null;
  const [choices, setChoices] = useState([]);
  const [status, setStatus] = useState('');
  function select(model) {
    setSettings(current => ({
      ...current, providers: Object.fromEntries(Object.entries(current.providers).map(([id, provider]) =>
        [id, {...provider, privacy_model: id === name ? model : null}]))
    }));
  }
  useEffect(() => {
    if (!enabled || !address) return;
    const controller = new AbortController();
    localModels(request, {localAddress: address}, controller.signal).then(setChoices).catch(() => {});
    return () => controller.abort();
  }, [enabled, address]);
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
  if (entry.type !== 'ollama') return null;
  return <div className="privacy-setting">
    <label className="checkbox-label"><input type="checkbox" checked={enabled} disabled={!address}
      onChange={event => select(event.target.checked ? entry.models[0] || '' : null)}/>
      <LockKeyhole size={15}/>Для приватных процессов</label>
    <small>{address ? 'Обезличивание на компьютере каждого пользователя. Модель анализа выбирается в чате.'
      : 'Укажите локальный адрес Ollama, например http://127.0.0.1:11434.'}</small>
    {enabled && <>
      <label>Модель для обезличивания<input list="privacy-models" value={entry.privacy_model}
        onChange={event => select(event.target.value)} placeholder="llama3.1:8b"/></label>
      <datalist id="privacy-models">{[...new Set([...choices, ...entry.models])].map(model => <option key={model} value={model}/>)}</datalist>
      <div className="button-row"><button type="button" className="button secondary" onClick={check}
        disabled={!address || !entry.privacy_model}>Проверить на этом компьютере</button>
        <small role="status">{status}</small></div>
      <small>Для доступа из браузера задайте OLLAMA_ORIGINS={location.origin} и перезапустите Ollama.</small>
    </>}
  </div>;
}
