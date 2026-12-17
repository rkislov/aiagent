import React, {useEffect, useState} from 'react';
import {ArrowLeft, Download, FileText} from 'lucide-react';

export default function SourceFragment({file, index, end}) {
  const [fragment, setFragment] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const request = new AbortController();
    fetch(`/api/files/${file}/fragments/${index}` + (end ? '?end=' + end : ''), {signal: request.signal})
      .then(async response => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Не удалось открыть исходник');
        setFragment(result);
      })
      .catch(error => {if (!request.signal.aborted) setError(error.message);});
    return () => request.abort();
  }, [file, index, end]);

  return <main className="workspace-page mx-auto max-w-3xl">
    <header className="page-heading">
      <div>
        <h1>Фрагмент исходника</h1>
        {fragment && <p>{fragment.location}</p>}
      </div>
      <a className="button secondary inline-flex items-center gap-2" href="/"><ArrowLeft size={17}/>К диалогам</a>
    </header>
    <section className="panel" aria-label="Исходный документ">
      {error ? <p role="alert">{error}</p> : fragment ? <>
        <div className="panel-heading"><FileText size={18}/><h2 className="break-words">{fragment.name}</h2></div>
        <blockquote className="my-5 whitespace-pre-wrap break-words border-l-2 pl-4">{fragment.text || 'Пустой фрагмент'}</blockquote>
        <a className="button secondary inline-flex items-center gap-2" href={fragment.download} download><Download size={17}/>Скачать исходник</a>
      </> : <p role="status">Открываю фрагмент…</p>}
    </section>
  </main>;
}
