import {sourceMarker} from './artifact-library';
import React from 'react';
import {CodeXml, FileText, Mail, ChevronRight, X} from 'lucide-react';
import {draftSources, splitDraftMessage} from './client-draft';

function Materials({source, context, onEdit}) {
  const title = source === 'outlook' ? 'Письмо' : 'Код';
  const first = context.split('\n', 1)[0].replace(/^Тема письма — /, '');
  return <div className={'draft-materials draft-' + source}>
    <details>
      <summary>
        <ChevronRight size={16}/>
        <strong>{title}</strong>
        <span>{first}</span>
      </summary>
      {onEdit ? <textarea aria-label={title + ' из ' + draftSources[source]} spellCheck={false}
        value={context} onChange={event => onEdit(event.target.value)} />
        : <pre>{context}</pre>}
    </details>
    {onEdit && <button type="button" className="draft-remove" title="Убрать из задания" aria-label="Убрать из задания"
      onClick={() => onEdit(null)}><X size={16}/></button>}
  </div>;
}

export default function ClientDraft({draft, agent, onEdit}) {
  const Icon = {word:FileText, outlook:Mail, vscode:CodeXml}[draft.source];
  return <section className="client-draft" aria-label="Подготовленное задание">
    <div className="draft-origin"><Icon size={16}/>Черновик из {draftSources[draft.source]}</div>
    <h2>{agent}</h2>
    <p>Проверьте задание перед отправкой.</p>
    {draft.context != null && draft.source !== 'word' && <Materials {...draft} onEdit={onEdit}/>}
  </section>;
}

export function UserMessage({text}) {
  const marker=text?.startsWith('Измени артефакт. ')?text.indexOf(sourceMarker):-1;
  if(marker>=0)return <>{text.slice(0,marker)}
    <details className="art-original"><summary>Исходник артефакта</summary><pre>{text.slice(marker+sourceMarker.length)}</pre></details>
  </>;
  const parts = splitDraftMessage(text);
  return parts ? <>{parts.task}<Materials {...parts}/></> : text;
}
