import React, {useState} from 'react';
import {ArrowLeft, Folder, Pencil, Trash2} from 'lucide-react';

export default function QuickActionCategories({categories, counts, saving, onSave, onBack}) {
  const [change, setChange] = useState(null);
  const [query, setQuery] = useState('');
  const visible = categories.filter(name => name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));

  async function submit(event) {
    event.preventDefault();
    if (await onSave(change.category, change.name)) setChange(null);
  }

  return <section className="quick-categories" aria-label="Управление категориями">
    <div className="quick-category-toolbar">
      <button type="button" className="button secondary" disabled={saving} onClick={onBack}><ArrowLeft size={16}/>К действиям</button>
      {categories.length > 10 && <input type="search" aria-label="Поиск категории" placeholder="Поиск категории"
        value={query} onChange={event => setQuery(event.target.value)}/>}
    </div>
    {!categories.length && <p className="muted">Чтобы создать категорию, укажите её название в карточке действия.</p>}
    {!!categories.length && !visible.length && <p className="muted">Категории не найдены.</p>}
    <ul className="quick-action-list quick-category-list">
      {visible.map(category => <li key={category}>
        {change?.category === category ? <form onSubmit={submit} className="quick-category-change">
          {change.name === null ? <p>Удалить категорию «{category}»? Её карточки перейдут в «Без категории».</p>
            : <label>Новое название<input autoFocus required maxLength={50} value={change.name} disabled={saving}
              onChange={event => setChange({...change, name: event.target.value})}/></label>}
          <div className="button-row">
            <button type="submit" className="button primary" disabled={saving || change.name?.trim() === ''}>
              {change.name === null ? 'Удалить категорию' : 'Сохранить название'}</button>
            <button type="button" className="button secondary" disabled={saving} onClick={() => setChange(null)}>Отмена</button>
          </div>
        </form> : <>
          <span className="quick-category-name"><Folder size={17} aria-hidden="true"/><strong>{category}</strong>
            <small>Действия · {counts.get(category)}</small></span>
          <button type="button" className="quick-icon-button" disabled={saving} aria-label={`Переименовать «${category}»`}
            title="Переименовать категорию" onClick={() => setChange({category, name: category})}><Pencil size={17} aria-hidden="true"/></button>
          <button type="button" className="quick-icon-button" disabled={saving} aria-label={`Удалить «${category}»`}
            title="Удалить категорию" onClick={() => setChange({category, name: null})}><Trash2 size={17} aria-hidden="true"/></button>
        </>}
      </li>)}
    </ul>
  </section>;
}
