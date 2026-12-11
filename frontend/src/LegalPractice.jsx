import React, {useEffect, useRef, useState} from 'react';
import {Search} from 'lucide-react';
import {uploadOfficeFile} from './officeUpload';
import KadChrome from './KadChrome';

export default function LegalPractice({busy, onLaunch}) {
  const [query, setQuery] = useState('');
  const [quote, setQuote] = useState('');
  const [links, setLinks] = useState('');
  const [copy, setCopy] = useState(null);
  const [browserCopy, setBrowserCopy] = useState(null);
  const [copyUrl, setCopyUrl] = useState('');
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');
  const upload = useRef(null);
  useEffect(() => () => upload.current?.abort(), []);

  async function submit(event) {
    event.preventDefault();
    setError('');
    const selected = links.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    if (selected.length > 3) {
      setError('Можно добавить до трёх ссылок.');
      return;
    }
    if (browserCopy?.text) {
      onLaunch({query: query.trim(), quote: quote.trim(), specific_act: true,
        browser_text: {url: browserCopy.url, text: browserCopy.text, pages: browserCopy.pages}});
      return;
    }
    let uploaded_copy;
    if (browserCopy || copy || copyUrl.trim()) {
      const fileToUpload = browserCopy?.file || copy;
      const sourceUrl = browserCopy?.url || copyUrl.trim();
      if (!fileToUpload || !sourceUrl || !/\.pdf$/i.test(fileToUpload.name) || fileToUpload.size > 12 * 1024 * 1024) {
        setError('Укажите ссылку на акт и приложите его PDF до 12 МиБ.');
        return;
      }
      const request = new AbortController();
      upload.current = request;
      setUploading(true);
      try {
        const file = await uploadOfficeFile(fileToUpload, request.signal);
        if (request.signal.aborted) return;
        uploaded_copy = {file_id: file.id, url: sourceUrl};
      } catch (failure) {
        if (!request.signal.aborted) setError(failure.message);
        return;
      } finally {
        if (!request.signal.aborted) setUploading(false);
      }
    }
    onLaunch({query: query.trim(), quote: quote.trim(), links: selected, uploaded_copy});
  }

  return <form className="grid gap-3" onSubmit={submit}>
    <label>Правовой вопрос
      <textarea required minLength={3} maxLength={350} rows={2} value={query} onChange={event => setQuery(event.target.value)}
        placeholder="Например, взыскание неустойки за просрочку поставки"/>
    </label>
    <p className="muted text-sm">В поисковый сервис уйдёт только текст правового вопроса. Поиск охватывает Верховный Суд и КАД.</p>
    <KadChrome busy={busy || uploading} onFile={setBrowserCopy}/>
    {browserCopy && <p role="status">{browserCopy.file ? `Из Chrome получен акт ${browserCopy.file.name}.` : 'Получен текст акта из Chrome.'}{' '}
      <button type="button" className="button secondary" onClick={() => setBrowserCopy(null)}>Убрать</button></p>}
    <details>
      <summary>Сверить цитату или проверить известные акты</summary>
      <label>Точная цитата, если есть
        <textarea maxLength={500} rows={2} value={quote} onChange={event => setQuote(event.target.value)}/>
      </label>
      <label>Ссылки на акты или карточки дел
        <textarea rows={2} maxLength={4900} placeholder="До трёх ссылок, каждая с новой строки"
          value={links} onChange={event => setLinks(event.target.value)}/>
      </label>
      <label>Ссылка на акт в загружаемой копии
        <input type="url" disabled={!!browserCopy} maxLength={1600} value={copyUrl} onChange={event => setCopyUrl(event.target.value)}/>
      </label>
      <label>PDF акта, скачанный вручную
        <input type="file" disabled={!!browserCopy} accept=".pdf" onChange={event => setCopy(event.target.files[0] || null)}/>
      </label>
    </details>
    {error && <p role="alert" className="quick-action-error">{error}</p>}
    <button className="button primary justify-self-start" disabled={busy || uploading || query.trim().length < 3}>
      <Search size={16}/>{uploading ? 'Загружаю PDF…' : 'Найти, сверить и собрать Word'}
    </button>
  </form>;
}
