import React, {useState} from 'react';
import {PanelRightOpen, Copy, FileDown} from 'lucide-react';
import {zipSync} from 'fflate';
import {exportWord} from '../../extensions/desktop-client/src/word-export.mjs';

export default function PrivateAnswer({onPreview, result, restoration, unusedValues, notify, reportError}) {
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
