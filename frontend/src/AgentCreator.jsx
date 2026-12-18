import React, {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {ArrowRight, BookOpen, Boxes, CalendarClock, ClipboardCheck, Code2, FilePenLine, FileText,
  FolderOpen, Play, Plus, Search, ServerCog, ShieldCheck, SquareCode, TestTubeDiagonal, Wrench, X} from 'lucide-react';
import {filterTemplates} from './template-catalog';

const icons = {'Договоры': FileText, 'Данные': Boxes, 'Разработка': Code2, 'Офис': BookOpen};
const roles = {
  software_tester: [TestTubeDiagonal, '#16a48a'],
  devops_engineer: [ServerCog, '#3485e6'],
  software_developer: [SquareCode, '#8964ef'],
  devsecops_engineer: [ShieldCheck, '#e0782f'],
  standards_controller: [ClipboardCheck, '#2095b0'],
  technical_writer: [FilePenLine, '#c75a9b'],
};
const post = body => ({method: 'POST', body: JSON.stringify(body)});

function TemplateIcon({item}) {
  const [Icon, tint] = Object.hasOwn(roles,item.id) ? roles[item.id] : [icons[item.category] || BookOpen];
  return <span className="template-icon" style={tint ? {'--template-tint':tint} : undefined} aria-hidden="true">
    <Icon size={20}/>
  </span>;
}

function TemplateCapabilities({guides, tools}) {
  return <>
    {!!guides?.length && <div className={tools?.length ? '' : 'template-wide'}>
      <dt><BookOpen size={16}/>Личные навыки · {guides.length}</dt>
      <dd><ul className="template-guides">{guides.map(guide => <li key={guide.name}>
        <strong>{guide.name}</strong>{guide.description && <span>{guide.description}</span>}
      </li>)}</ul></dd>
    </div>}
    {!!tools?.length && <div className={guides?.length ? '' : 'template-wide'}>
      <dt><Wrench size={16}/>Инструменты · {tools.length}</dt>
      <dd><ul className="template-tools">{tools.map(tool =>
        <li key={tool.name} title={tool.name}>{tool.title || tool.name}</li>)}</ul></dd>
    </div>}
  </>;
}

function Dialog({label, onClose, className = '', children}) {
  const panel = useRef(null);
  useEffect(() => {panel.current.showModal();}, []);
  return <dialog ref={panel} className={`template-dialog ${className}`} aria-label={label} onCancel={onClose}>
    <button className="template-close" type="button" aria-label="Закрыть" onClick={onClose}><X size={20}/></button>
    {children}
  </dialog>;
}

export default function AgentCreator({onCreate, onCatalog}) {
  return <div className="button-row">
    <button type="button" className="button secondary" onClick={() => onCreate(null,true)}><FileText size={16}/>Из .md</button>
    <button type="button" className="button secondary" onClick={onCatalog}><BookOpen size={16}/>Каталог шаблонов</button>
    <button type="button" className="button primary" onClick={() => onCreate()}><Plus size={16}/>Новый агент</button>
  </div>;
}

export function TemplateCatalog({api, models, model, onClose, onInstalled, onTrial, onConfigure, onConnections, canConfigureModels}) {
  const [items, setItems] = useState(null);
  const [selected, setSelected] = useState(null);
  const [saved, setSaved] = useState(null);
  const [category, setCategory] = useState('');
  const [query, setQuery] = useState('');
  const [choice, setChoice] = useState(models.includes(model) ? model : models[0] || '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const grid = useRef(null), previousCard = useRef(-1);
  useLayoutEffect(() => {
    if (!selected) grid.current?.children[previousCard.current]?.focus();
  }, [selected]);
  useEffect(() => {
    const controller = new AbortController();
    api('/agent-templates', {signal: controller.signal}).then(response => {
      if (!controller.signal.aborted) setItems(response);
    }).catch(error => {if (!controller.signal.aborted) setError(error.message);});
    return () => controller.abort();
  }, [api]);

  function open(item) {
    setSelected(item);
    setSaved(null);
    setError('');
  }

  async function install(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const agent = await api('/agent-templates/' + selected.id + '/install', post({model: choice}));
      setSaved(agent);
      await onInstalled();
    } catch (error) {
      setError(error.message);
    } finally {
      setBusy(false);
    }
  }

  function run(action) {
    setBusy(true);
    setError('');
    Promise.resolve(action()).catch(error => setError(error.message)).finally(() => setBusy(false));
  }

  const categories = [...new Set((items || []).map(item => item.category))];
  const visible = filterTemplates(items || [],category,query);
  return <Dialog label="Каталог шаблонов" onClose={onClose}>
    {selected ? <div className="template-preview">
      <button autoFocus className="button secondary" type="button" disabled={busy} onClick={() => open(null)}>Все шаблоны</button>
      <h2><TemplateIcon item={selected}/>{selected.title}</h2>
      <dl>
        <div><dt>Что передать</dt><dd>{selected.input}</dd></div>
        <div><dt>Результат</dt><dd>{selected.result}</dd></div>
        <TemplateCapabilities guides={selected.guides} tools={selected.tools}/>
        <div><dt>Подключения для работы</dt><dd>{selected.sources.length ? <ul>
          {selected.sources.map(source => <li key={source.id}>{source.title}{source.enabled ? ' · включено' : ''}</li>)}
        </ul> : <>Достаточно модели и переданных материалов.
          {selected.tools?.some(tool => tool.name === 'git_repository') &&
            <small>Для чтения публичного репозитория по ссылке включите «Инструменты → Веб-поиск» в чате.</small>}
        </>}</dd></div>
        <div><dt>Пробный запуск</dt><dd>{selected.trial}<small>{selected.samples.join(' · ')}</small></dd></div>
      </dl>
      {saved ? <>
        <p role="status">Личная копия создана</p>
        <div className="button-row">
          <button type="button" className="button primary" disabled={busy} onClick={() => run(() => onTrial(saved))}><Play size={16}/>Пробный запуск</button>
          <button type="button" className="button secondary" disabled={busy} onClick={() => onConfigure(saved, selected)}>
            <CalendarClock size={16}/>Настроить запуск</button>
        </div>
      </> : <form onSubmit={install}>
        <label>Модель<select required value={choice} onChange={event => setChoice(event.target.value)} disabled={busy || !models.length}>
          <option value="" disabled>Выберите модель</option>{models.map(item => <option key={item}>{item}</option>)}
        </select></label>
        {models.length > 0 && <button className="button primary" disabled={busy || !models.includes(choice)}><Plus size={16}/>Создать личную копию</button>}
        {!models.length && (canConfigureModels
          ? <button className="button secondary" type="button" onClick={onConnections}>Открыть настройки моделей</button>
          : <p className="muted">Для запуска нужна модель. Подключить её может администратор.</p>)}
      </form>}
    </div> : <>
      <h2>Каталог шаблонов</h2>
      <label className="template-search"><Search size={18}/><input type="search" aria-label="Поиск шаблонов" value={query} onChange={event => setQuery(event.target.value)}
        placeholder="Роль, навык или инструмент"/></label>
      {categories.length > 0 && <div className="template-categories" aria-label="Категории">
        {['', ...categories].map(item => <button key={item} type="button" className="button secondary"
          aria-pressed={category === item} onClick={() => setCategory(item)}>{item || 'Все'}</button>)}
      </div>}
      {items === null && !error && <p role="status">Загружаем шаблоны…</p>}
      {items && !visible.length && <p className="muted">Шаблонов по этому запросу нет.</p>}
      <div className="template-grid" ref={grid}>
        {visible.map((item,index) => {
          const counts = [item.guides?.length && 'Навыки '+item.guides.length,
            item.tools?.length && 'Инструменты '+item.tools.length].filter(Boolean).join(' · ');
          return <button className="template-card" key={item.id} type="button" onClick={() => {
            previousCard.current=index;open(item);
          }}>
            <span className="template-card-title"><TemplateIcon item={item}/><strong>{item.title}</strong></span>
            <span>{item.result}</span>
            <span className="template-card-link">{counts || 'Открыть'}<ArrowRight size={15}/></span>
          </button>;
        })}
      </div>
    </>}
    {error && <p role="alert" className="source-result source-error">{error}</p>}
  </Dialog>;
}

export function TemplateAutomation({agent, template, folders, onClose, onSchedule, onFolder}) {
  const [folder, setFolder] = useState(folders[0]?.id || '');
  return <Dialog label="Настроить запуск" onClose={onClose} className="template-automation">
    <h2>Настроить запуск</h2>
    <p>{agent.title || agent.name}</p>
    <div className="template-rule-options">
      {template?.folder && <section>
        <h3><FolderOpen size={18}/>При добавлении договора</h3>
        <label>Умная папка<select value={folder} onChange={event => setFolder(event.target.value)}>
          {!folders.length && <option value="">Создайте умную папку</option>}
          {folders.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>
        <button className="button secondary" type="button" onClick={() => onFolder(folder)}>Настроить автопроверку</button>
      </section>}
      <section>
        <h3><CalendarClock size={18}/>По расписанию</h3>
        <p>Выберите время, частоту и задание.</p>
        <button className="button secondary" type="button" onClick={onSchedule}>Настроить расписание</button>
      </section>
    </div>
  </Dialog>;
}
