import React, {useEffect, useRef, useState} from 'react';
import {ArrowUp, Check, Copy, ExternalLink, LockKeyhole, MessageCircleQuestion, Square, X} from 'lucide-react';
import Markdown from './Markdown';

function FolderAnswer({result, onClose}) {
  const [copy, setCopy] = useState('');
  const sources = result.sources.map((row, i) => ({...row, number:i+1}));
  const cited = sources.filter(row => row.cited);
  const links = cited.length ? cited : sources;
  const urls = new Set(links.map(row => row.url));
  const count = new Set(sources.map(row => row.url.split('&')[0])).size;

  async function copyAnswer() {
    try {
      await navigator.clipboard.writeText(result.answer.replace(/\]\(\/\?source=/g, '](' + location.origin + '/?source='));
      setCopy('Скопировано');
    } catch {setCopy('Выделите текст вручную');}
  }

  return <section aria-label="Ответ по папке" className="folder-answer">
    <header>
      <strong>{result.question}</strong>
      <button type="button" aria-label="Копировать ответ" title="Копировать ответ" onClick={copyAnswer}>
        {copy === 'Скопировано' ? <Check size={16}/> : <Copy size={16}/>}
      </button>
      <button type="button" aria-label="Закрыть ответ" title="Закрыть ответ" onClick={onClose}><X size={17}/></button>
    </header>
    {copy && <small role="status">{copy}</small>}
    {result.partial && <p className="folder-coverage">Учтена только часть материалов. Файлов в выборке — {count} из {result.total}.</p>}
    <Markdown text={result.answer} sourceUrls={urls}/>
    <details className="folder-citations">
      <summary>{cited.length ? 'Источники ответа' : 'Переданные фрагменты'} · {links.length}</summary>
      {!cited.length && <small>Модель не сослалась на конкретные фрагменты. Сверьте ответ с материалами.</small>}
      {links.map(row => <a key={row.number} href={row.url} target="_blank" rel="noopener noreferrer">
        <b>{row.number}</b><span>{row.name}<small>{row.excerpt}</small></span><ExternalLink size={14}/>
      </a>)}
    </details>
  </section>;
}

export default function FolderQuestion({api, folder, models, defaultModel, localOnly, disabled}) {
  const [question, setQuestion] = useState('');
  const [choice, setChoice] = useState(defaultModel);
  const [result, setResult] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(null);
  const revision = useRef(0);
  const field = useRef(null);
  const model = models.includes(choice) ? choice : models[0];
  const reason = !folder.count ? 'Добавьте документы, чтобы задать вопрос по папке.' :
    !model ? (localOnly ? 'Для приватного вопроса нужна доверенная локальная модель.' : 'Для ответа подключите модель чата.') : '';

  useEffect(() => () => active.current?.abort(), []);

  function stop() {
    active.current?.abort();
    active.current = null;
    setPending(false);
    field.current?.focus();
  }

  async function ask(event) {
    event.preventDefault();
    const text = question.trim();
    if (active.current || disabled || reason || !text) return;
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setError('');
    try {
      const data = await api('/smart-folders/'+folder.id+'/ask', {
        method:'POST', signal:controller.signal, cache:'no-store',
        body:JSON.stringify({question:text, model, local_only:localOnly}),
      });
      if (controller.signal.aborted) return;
      setResult({...data, question:text, revision:++revision.current});
      setQuestion('');
    } catch (e) {
      if (!controller.signal.aborted) setError(e.message);
    } finally {
      if (active.current === controller) {
        active.current = null;
        setPending(false);
      }
    }
  }

  return <div className="folder-qa">
    <form onSubmit={ask} aria-label="Задать вопрос по папке">
      <label htmlFor="folder-question"><MessageCircleQuestion size={17}/>Вопрос по папке</label>
      {reason ? <small>{reason}</small> : <>
        <textarea id="folder-question" value={question} maxLength={4000} rows={2}
          placeholder="Например, какие сроки указаны в документах?" readOnly={pending} ref={field}
          onChange={event => {setError(''); setQuestion(event.target.value);}}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form.requestSubmit();
            }
          }}/>
        <footer>
          <small role="status">{pending ? 'Ищу ответ по документам…' : localOnly ?
            <><LockKeyhole size={13}/>Только локальная модель</> : 'Модель получит вопрос и фрагменты этой папки'}</small>
          <select aria-label="Модель для ответа по папке" value={model} disabled={pending || disabled}
            onChange={event=>setChoice(event.target.value)} title={model}>
            {models.map(ref=><option key={ref}>{ref}</option>)}
          </select>
          {pending ? <button className="button secondary" type="button" onClick={stop}><Square size={13}/>Стоп</button> :
            <button type="submit" className="button primary" disabled={!question.trim() || disabled}>
              <ArrowUp size={16}/>Спросить
            </button>}
        </footer>
      </>}
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <FolderAnswer key={result.revision} result={result} onClose={()=>{setResult(null);field.current?.focus();}}/>}
  </div>;
}
