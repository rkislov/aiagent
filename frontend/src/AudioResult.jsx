import React from 'react';
import {AlertTriangle, Check, ChevronDown, Download, FileAudio, RotateCw, X} from 'lucide-react';
import {draftWithRecording,needsReview} from './audio-quality';
import {audioDuration} from './audio-progress';
import {saveTranscript} from './audio';

const labels = {small:'Сервер · Small', base:'Сервер · Base', local:'На устройстве · Base'};
const plural = new Intl.PluralRules('ru');
const countWords = n => n+' '+({one:'слово',few:'слова'}[plural.select(n)]||'слов');

export function AudioResult({row,privateMode,disabled,select,insert,remove,retry}) {
  const selected = row.versions[row.selection];
  const quality = selected?.quality || row.quality;
  const label = labels[selected?.model || row.model];
  const inserted = !needsReview(row);
  const failed = !!row.error || row.quality.level === 'empty';
  const warning = failed || selected?.partial || quality.level !== 'ok';
  const source = failed ? row.model : selected.model;
  const local = source === 'local';
  const target = row.expired ? row.model : source === 'small' ? 'base' : 'small';
  const model = target === 'base' ? 'Base' : 'Small';
  const retryLabel = row.expired ? 'Загрузить снова · '+model :
    local ? 'На сервере · Small' : 'Повторить · '+model;
  const tooLarge = draftWithRecording(row).length > 100000;
  return <section className="recording-card" aria-label={'Аудио · '+row.name}>
    <div className="recording-head">
      <FileAudio aria-hidden="true" size={16}/>
      <strong title={row.name}>{row.name}</strong>
      {row.versions.length>1
        ? <select aria-label={'Версия расшифровки '+row.name} value={row.selection} disabled={disabled}
            onChange={event=>select(Number(event.target.value))}>
            {row.versions.map((v,index)=><option key={v.model} value={index}>{labels[v.model]}</option>)}
          </select>
        : <span>{label}</span>}
      <button type="button" disabled={disabled} onClick={remove} aria-label={'Убрать запись '+row.name}
        title={row.inserted?'Убрать запись и оставить текст в сообщении':'Убрать запись и расшифровку'}><X size={15}/></button>
    </div>
    <div className="recording-status" data-warning={warning||undefined} role="status">
      {warning?<AlertTriangle size={14} aria-hidden="true"/>:<Check size={15} aria-hidden="true"/>}
      <span>{row.duration>0 && audioDuration(row.duration)+' · '}{countWords(quality.words)} · {selected?.partial&&'Часть записи · '}
        {row.expired?'Время хранения истекло. Можно загрузить запись снова без выбора файла.':
          row.error || (failed ? row.quality.message : quality.message)}
        {failed && selected && ' Показана прежняя версия.'}
        {tooLarge && ' В сообщение поместится до 100 000 знаков. Скачайте TXT, уберите карточку и прикрепите текст как документ.'}
      </span>
    </div>
    {selected&&<details className="recording-preview">
      <summary aria-label="Показать или скрыть расшифровку"><ChevronDown size={14}/><span>{selected.text.slice(0,200)}</span></summary>
      <pre tabIndex={0} aria-label="Текст расшифровки">{selected.text}</pre>
    </details>}
    <div className="recording-actions">
      {selected && (inserted?<span className="recording-inserted"><Check size={14}/>В сообщении</span>:
        !tooLarge&&<button type="button" className="recording-insert" disabled={disabled} onClick={insert}>
          {row.inserted?'Заменить в чате':'Вставить в чат'}</button>)}
      {!privateMode&&<button type="button" disabled={disabled} onClick={()=>retry(target)}
        title={row.expired||local?'Отправить запись на сервер для распознавания':'Повторить другой моделью без новой загрузки'}>
        <RotateCw aria-hidden="true" size={13}/>{retryLabel}
      </button>}
      {selected&&<button type="button" disabled={disabled} onClick={()=>saveTranscript(selected)}
        aria-label={'Скачать расшифровку '+row.name}><Download size={15}/>TXT</button>}
    </div>
  </section>;
}
