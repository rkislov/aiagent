import React, {useState} from 'react';
import {GitBranch, PanelRightOpen, BookmarkPlus, Copy, FileDown, FileText, ListPlus, ThumbsDown, ThumbsUp} from 'lucide-react';

export default function AnswerActions({onFork, onPreview, text, rating, onRate, onReuse, notify, reportError,
  wordUrl, pdfUrl, wordReport, wordLayout, wordGuideTitle}) {
  const [saving, setSaving] = useState(false);
  const wordLabel=wordLayout==='resume'?'Скачать резюме в Word':wordLayout==='standard'?'Скачать документ Word':'Скачать отчёт Word';
  async function rate(next) {
    setSaving(true);
    try {
      await onRate(rating === next ? null : next);
    } catch (error) {
      reportError(error);
    } finally {
      setSaving(false);
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      notify('Ответ скопирован');
    } catch {
      reportError(Error('Не удалось скопировать ответ. Проверьте доступ к буферу обмена.'));
    }
  }
  return <>
    {wordReport && <div className="mt-3"><a className="button secondary inline-flex items-center gap-2" href={wordUrl} download
      title={wordGuideTitle?'Автоматически выбран навык «'+wordGuideTitle+'»':undefined}>
      <FileDown size={17}/>{wordLabel}
    </a></div>}
    <div className="answer-actions mt-2 flex items-center gap-1" role="group" aria-label="Действия с ответом">
    {onFork&&<button type="button" aria-label="Создать ветку от ответа" title="Создать ветку от ответа" onClick={onFork}><GitBranch size={16}/></button>}
    {onPreview&&<button type="button" className="chat-toolbar-button" aria-label="Открыть ответ рядом" title="Открыть ответ рядом" onClick={onPreview}><PanelRightOpen size={16}/></button>}
    <button type="button" aria-label="Хорошо" title="Хорошо" aria-pressed={rating === 'good'} disabled={saving} onClick={() => rate('good')}><ThumbsUp size={16}/></button>
    <button type="button" aria-label="Плохо" title="Плохо" aria-pressed={rating === 'bad'} disabled={saving} onClick={() => rate('bad')}><ThumbsDown size={16}/></button>
    <button type="button" aria-label="Копировать ответ" title="Копировать ответ" onClick={copy}><Copy size={16}/></button>
    {!wordReport && <a className="answer-download" href={wordUrl} download aria-label="Скачать ответ в Word" title="Скачать ответ в Word"><FileDown size={16}/></a>}
    <a className="answer-download answer-download-pdf" href={pdfUrl} download
      aria-label="Скачать ответ в PDF" title="Скачать ответ в PDF">
      <FileText size={16} aria-hidden="true"/><span>PDF</span>
    </a>
    <button type="button" aria-label="Запомнить" title="Запомнить" onClick={() => onReuse('rule')}><BookmarkPlus size={16}/></button>
    <button type="button" aria-label="Сохранить как быстрое действие" title="Сохранить как быстрое действие"
      onClick={() => onReuse('action')}><ListPlus size={16}/></button>
    </div>
  </>;
}
