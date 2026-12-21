import React, {useState} from 'react';
import {FilePenLine, PanelRightOpen, Copy, FileDown, Presentation, Download} from 'lucide-react';
import {savePrivateWord, wordReporter} from './private-word-audit.js';
import {zipSync} from 'fflate';
import {exportWord} from '../../extensions/desktop-client/src/word-export.mjs';

const slideForms = {one:'слайд', few:'слайда', many:'слайдов'};
const forms = new Intl.PluralRules('ru');

export function PrivateDeck({deck}) {
  const [failed, setFailed] = useState(false);
  if (!deck) return null;
  if (deck.error) return <p role="alert">{deck.error}</p>;
  function download() {
    try {
      const link = document.createElement('a');
      const url = URL.createObjectURL(deck.file);
      link.href = url;
      link.download = 'aiagent — презентация.pptx';
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      link.click();
      setFailed(false);
    } catch { setFailed(true); }
  }
  return <div className="private-deck">
    <button type="button" className="button secondary" onClick={download}>
      <Presentation size={21}/><span>Скачать PPTX<small>PowerPoint · {deck.count} {slideForms[forms.select(deck.count)]}</small></span><Download size={17}/>
    </button>
    <small className="muted" role="status">{failed ? 'Не удалось скачать файл. Проверьте разрешения браузера.' :
      'Файл собран на устройстве. Скачайте копию, чтобы открыть его вне чата.'}</small>
  </div>;
}

export function PrivateReview({review, api}) {
  const [state,setState]=useState('');
  if(!review?.file)return null;
  async function download(){
    setState('saving');
    const {report}=wordReporter(api, 'review', review.ref);
    setState(await savePrivateWord(review.file,report));
  }
  return <div className="private-deck private-review">
    <button type="button" className="button secondary" onClick={download} disabled={state==='saving'}>
      <FilePenLine size={21}/><span>Скачать Word с правками<small>DOCX · Правок: {review.count}</small></span><Download size={17}/>
    </button>
    <small role="status">{state==='saved'?'Файл сохранён. ':''}{state==='error'?'Не удалось скачать файл. Проверьте разрешения браузера.':
      'В Word откройте «Рецензирование» → «Все исправления». Каждую правку можно принять или отклонить.'}</small>
  </div>;
}

export default function PrivateAnswer({api, createReview, review, onPreview, result, restoration, unusedValues, notify, reportError, deck}) {
  const [includeUnused, setIncludeUnused] = useState(false);
  async function downloadWord() {
    const {report}=wordReporter(api, 'summary');
    let file;
    try {
      const appendix = includeUnused && unusedValues.length
        ? '\n\nЗначения, не использованные в анализе\n\n' + unusedValues.join('\n')
        : '';
      const bytes = exportWord(result + appendix, zipSync);
      file = new File([bytes], 'aiagent — анализ документа.docx', {
        type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      });
    } catch {
      report('build_error');
      reportError(Error('Не удалось сформировать Word.'));
      return;
    }
    report('ready');
    const state=await savePrivateWord(file,report);
    if(state==='error')reportError(Error('Не удалось сохранить Word.'));
    if(state==='saved')notify('Файл сохранён');
  }

  return <div className="private-answer">
    <PrivateReview api={api} review={review}/>
    {createReview && <div className="private-deck private-review">
      <button type="button" className="button secondary" onClick={createReview}>
        <FilePenLine size={21}/><span>Создать Word с правками<small>По этому ответу и закреплённому DOCX</small></span>
      </button>
      <small>Копии с правками пока нет. При создании документа ответ и исходник снова пройдут обезличивание.</small>
    </div>}
    <PrivateDeck deck={deck}/>
    {restoration && <small className="muted text-xs w-full" role="status">{restoration}</small>}
    {onPreview&&<button type="button" className="chat-toolbar-button" aria-label="Открыть ответ рядом" title="Открыть ответ рядом" onClick={onPreview}><PanelRightOpen size={16}/></button>}
    <button type="button" className="chat-toolbar-button" title="Скопировать ответ" aria-label="Скопировать ответ"
      onClick={async () => {
        try {await navigator.clipboard.writeText(result); notify('Ответ скопирован');}
        catch {reportError(Error('Не удалось скопировать ответ.'));}
      }}><Copy size={16}/></button>
    <button type="button" className="chat-toolbar-button" onClick={downloadWord}><FileDown size={16}/>{review||createReview?'Скачать сводку':'Скачать Word'}</button>
    {!!unusedValues.length && <label className="checkbox-label"><input type="checkbox" checked={includeUnused}
      onChange={event => setIncludeUnused(event.target.checked)}/>Включить в Word пропущенные значения ({unusedValues.length})</label>}
  </div>;
}
