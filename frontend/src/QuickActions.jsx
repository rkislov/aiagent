import React, {useEffect, useState} from 'react';
import {ArrowRight, FilePenLine, FileText, Mail, Plus, SlidersHorizontal} from 'lucide-react';

const empty = {title: '', description: '', mode: 'prompt', prompt: ''};

export default function QuickActions({api, onRun, disabled, reportError}) {
  const [rows, setRows] = useState(null);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const request = new AbortController();
    api('/quick-actions', {signal: request.signal}).then(response => {if (!request.signal.aborted) setRows(response.actions);})
      .catch(error => {if (!request.signal.aborted) reportError(error);});
    return () => request.abort();
  }, [api]);

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const {actions} = await api('/quick-actions', {method: 'PUT', body: JSON.stringify({actions: draft})});
      setRows(actions);
      setDraft(null);
    } catch (error) {reportError(error);}
    finally {setSaving(false);}
  }

  function change(index, field, value) {
    setDraft(current => current.map((item, row) => row === index ? {...item, [field]: value} : item));
  }

  return <section className="quick-actions" aria-label="Быстрые действия">
    <div className="quick-actions-heading"><h3>Быстрые действия</h3>
      <button type="button" className="button secondary" disabled={!rows || disabled} onClick={() => setDraft(draft ? null : rows.map(item => ({...item})))}
        aria-expanded={!!draft}><SlidersHorizontal size={15}/>{draft ? 'Закрыть настройки' : 'Настроить'}</button></div>
    {draft ? <form className="quick-actions-form panel" onSubmit={save}>
      <fieldset disabled={saving}>
        {draft.map((item, index) => <div className="quick-action-row" key={index}>
          <div className="source-fields">
            <label>Название<input required maxLength={80} value={item.title} onChange={event => change(index, 'title', event.target.value)}/></label>
            <label>Тип действия<select value={item.mode} onChange={event => change(index, 'mode', event.target.value)}>
              <option value="prompt">Отправить запрос</option><option value="draft">Подготовить запрос в поле ввода</option>
              <option value="inbox">Разобрать почту IMAP</option></select></label>
            <label>Краткое описание<input maxLength={160} value={item.description} onChange={event => change(index, 'description', event.target.value)}/></label>
            <label>Текст запроса<textarea required maxLength={4000} rows={3} value={item.prompt} onChange={event => change(index, 'prompt', event.target.value)}/></label>
          </div>
          <button type="button" className="button secondary" onClick={() => setDraft(current => current.filter((_, row) => row !== index))}>Убрать действие</button>
        </div>)}
        <div className="button-row"><button type="submit" className="button primary">Сохранить</button>
          <button type="button" className="button secondary" disabled={draft.length >= 12} onClick={() => setDraft(current => [...current, {...empty}])}><Plus size={16}/>Добавить действие</button></div>
      </fieldset>
    </form> : <div className="suggestion-grid">{rows?.map((item, index) => {
      const Icon = item.mode === 'inbox' ? Mail : item.mode === 'draft' ? FilePenLine : FileText;
      return <button type="button" className="suggestion floating-tile rounded-2xl" key={index} disabled={disabled} onClick={() => onRun(item)}>
        <span className={'suggestion-icon color-' + index % 2}><Icon size={19}/></span>
        <strong>{item.title}<ArrowRight size={15}/></strong>{item.description && <small>{item.description}</small>}
      </button>;
    })}</div>}
  </section>;
}
