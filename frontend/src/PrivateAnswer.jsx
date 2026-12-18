import React, {useState} from 'react';
import {PanelRightOpen, Copy, FileDown, Presentation, Download} from 'lucide-react';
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

export default function PrivateAnswer({onPreview, result, restoration, unusedValues, notify, reportError, deck}) {
  const [includeUnused, setIncludeUnused] = useState(false);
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
      reportError(Error('Не удалось сформировать Word.'));
    }
  }

  return <div className="private-answer">
    <PrivateDeck deck={deck}/>
    {restoration && <small className="muted text-xs w-full" role="status">{restoration}</small>}
    {onPreview&&<button type="button" className="chat-toolbar-button" aria-label="Открыть ответ рядом" title="Открыть ответ рядом" onClick={onPreview}><PanelRightOpen size={16}/></button>}
    <button type="button" className="chat-toolbar-button" title="Скопировать ответ" aria-label="Скопировать ответ"
      onClick={async () => {
        try {await navigator.clipboard.writeText(result); notify('Ответ скопирован');}
        catch {reportError(Error('Не удалось скопировать ответ.'));}
      }}><Copy size={16}/></button>
    <button type="button" className="chat-toolbar-button" onClick={downloadWord}><FileDown size={16}/>Скачать Word</button>
    {!!unusedValues.length && <label className="checkbox-label"><input type="checkbox" checked={includeUnused}
      onChange={event => setIncludeUnused(event.target.checked)}/>Включить в Word пропущенные значения ({unusedValues.length})</label>}
  </div>;
}
