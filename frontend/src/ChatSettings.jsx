import React, {useEffect, useRef, useState} from 'react';
import {Bookmark, Bot, Plug, Scale, Search, SlidersHorizontal, X} from 'lucide-react';
import {RouteOptions} from './AutoRouting';
import ThemeToggle from './ThemeToggle';
import LegalPractice from './LegalPractice';
import {exchangeTools} from './exchange-tools';

export default function ChatSettings({auto, reasoningModels=[], privateMode, initialSection, onClose, models, model, setModel, agents, connected, onAgent,
  busy, legacy, exchangeAccess=[], sources, selectedSources, onSources, onSettings, knowledgePicker, memoryEnabled, memoryBusy, onMemoryChange,
  onManageMemory, accountMenu, onLegalPractice}) {
  const dialog = useRef(null);
  const [section, setSection] = useState(initialSection);
  const [search, setSearch] = useState('');
  useEffect(() => {dialog.current.showModal();}, []);
  const close = () => dialog.current.close();
  const selected = selectedSources ?? sources.filter(source => source.enabled).map(source => source.id);
  const exchange = sources.filter(source => source.enabled && ['exchange_server','exchange_online'].includes(source.id));
  const others = sources.filter(source => !exchange.includes(source));
  const toggleSource = (id, checked) => onSources(checked ? [...selected, id] : selected.filter(item => item !== id));
  const items = [
    {id: 'assistant', title: privateMode ? 'Модель анализа' : 'Модель и агент', icon: Bot, words: 'модель подключить отключить агент рассуждение авто приоритет скорость стоимость экономия доверенные качество переключение сбой таймаут замена резервная'},
    {id: 'sources', title: 'Источники и знания', icon: Plug, words: 'подключения папки база знаний почта exchange microsoft 365 календарь контакты черновик событие'},
    {id: 'memory', title: 'Память', icon: Bookmark, words: 'правила контекст запоминание'},
    ...(onLegalPractice ? [{id: 'legal', title: 'Судебная практика', icon: Scale, words: 'кад поиск суд'}] : []),
    {id: 'appearance', title: 'Интерфейс и профиль', icon: SlidersHorizontal, words: 'тема светлая темная тёмная авто учетная запись аккаунт'},
  ];
  const query = search.trim().toLowerCase();
  const matches = items.filter(item => !privateMode || ['assistant', 'appearance'].includes(item.id)).filter(item => `${item.title} ${item.words}`.toLowerCase().includes(query));
  const active = matches.find(item => item.id === section) ?? matches[0];

  return <dialog id="chat-settings" ref={dialog} onClose={onClose} className="dialog-settings" aria-labelledby="dialog-settings-title"
    onClick={event => {if (event.target === event.currentTarget) close();}}>
    <div className="dialog-settings-layout">
      <header className="dialog-settings-heading"><h2 id="dialog-settings-title">Настройки диалога</h2>
        <button type="button" className="chat-toolbar-button" aria-label="Закрыть настройки диалога" onClick={close}><X size={20}/></button></header>
      <div className="dialog-settings-content">
        <div className="dialog-settings-nav">
          <label className="dialog-settings-search"><Search size={16}/><input autoFocus type="search" value={search}
            aria-label="Поиск по настройкам" placeholder="Поиск по настройкам" onChange={event => setSearch(event.target.value)}/></label>
          <nav aria-label="Разделы настроек диалога">
            {matches.map(item => <button key={item.id} type="button" aria-current={active?.id === item.id ? 'true' : undefined}
              onClick={() => setSection(item.id)}><item.icon size={16}/><span>{item.title}</span></button>)}
          </nav>
        </div>
        <section className="dialog-settings-detail" aria-label={active?.title || 'Результаты поиска'}>
          {active ? <h3>{active.title}</h3> : <p className="muted">Настройки не найдены.</p>}
          {active?.id === 'assistant' && <>
            <div className="chat-settings-grid grid gap-3">
              <label>Модель чата<select aria-label="Модель чата" value={auto?.policy ? 'auto' : model} disabled={busy} onChange={event => {
                const enabled=event.target.value==='auto';
                auto?.setEnabled(enabled);
                if (!enabled) setModel(event.target.value);
              }}>
                {auto && <option value="auto">Авто · по задаче</option>}
                {models.map(item => <option key={item} value={item}>{item}{reasoningModels.includes(item)?' · рассуждение':''}</option>)}
              </select></label>
              {!privateMode && <label>Агент<select aria-label="Подключить агента" value={connected || ''} disabled={busy} onChange={event => onAgent(event.target.value)}>
                <option value="">Обычный чат</option>
                {agents.map(item => <option key={item.name} value={item.name}>{item.display_name || item.name}</option>)}
              </select></label>}
            </div>
            {auto?.policy ? <RouteOptions {...auto} privateMode={privateMode} busy={busy}/> :
            <small className="muted">{models.some(item=>reasoningModels.includes(item))
              ? 'У моделей с отметкой «рассуждение» можно менять уровень у поля ввода. В режиме «Авто» уровень зависит от сложности задачи. Высокие уровни могут увеличить время ответа и расход токенов.'
              : 'У выбранных моделей нет настройки рассуждения.'}</small>}
            {privateMode && <p className="muted">Модель получит только обработанный текст текущего запроса. Агент, источники и история отключены.</p>}
            {!privateMode && connected && <p className="muted">{auto?.policy
              ? 'Автовыбор меняет модель ответа только на время задания. Настройки и навыки агента сохраняются.'
              : connected.startsWith('shared_') ? 'Общий агент использует модель чата.'
              : 'Агент использует свою модель и навыки. При его отключении история сохраняется.'}</p>}
          </>}
          {active?.id === 'sources' && <div className="chat-context-options grid gap-2">
            {knowledgePicker}
            {!exchange.length && <button type="button" className="button secondary" disabled={busy}
              onClick={() => {close(); onSettings('exchange_server');}}>Подключить Exchange</button>}
            {exchange.map(source => {
              const tools = source.tools.filter(name => exchangeTools[name] && (!connected || exchangeAccess.includes(name)));
              const enabled = tools.length > 0 && (legacy || selected.includes(source.id));
              return <div key={source.id} className="exchange-chat-source">
                <label className="checkbox-label">
                  {!legacy && <input type="checkbox" disabled={busy || !tools.length} checked={enabled}
                    onChange={event => toggleSource(source.id, event.target.checked)}/>}
                  {source.title}
                </label>
                <small className="muted">{tools.length === 0
                  ? 'Добавьте навыки Exchange в конструкторе агента или выберите обычный чат.'
                  : enabled ? tools.map(name => exchangeTools[name].title.split(' · ')[0]).join(' · ')
                    : 'Отключено в этом чате'}</small>
                {source.id === 'exchange_online' && !source.tools.includes('exchange_online_create_draft') &&
                  <button type="button" className="studio-link" disabled={busy}
                    onClick={() => {close(); onSettings(source.id);}}>Настроить запись в Microsoft 365</button>}
              </div>;
            })}
            {!connected && <details className="chat-sources">
              <summary><Plug size={15}/>{exchange.length ? 'Другие источники' : 'Источники этого чата'} · {others.filter(source => source.enabled && selected.includes(source.id)).length}</summary>
              <div className="chat-sources-menu">
                {others.map(source => <label className="checkbox-label" key={source.id}>
                  <input type="checkbox" disabled={busy || !source.enabled} checked={source.enabled && selected.includes(source.id)}
                    onChange={event => toggleSource(source.id, event.target.checked)}/>
                  {source.title}{!source.enabled && <small>не настроено</small>}
                </label>)}
                <button type="button" className="button secondary" disabled={busy} onClick={() => {close(); onSettings();}}>Настроить подключения</button>
                <button type="button" className="button secondary" disabled={busy || !selected.length} onClick={() => onSources([])}>Отключить все в чате</button>
              </div>
            </details>}
          </div>}
          {active?.id === 'memory' && <>
            <label className="checkbox-label"><input type="checkbox" checked={memoryEnabled} disabled={busy || memoryBusy}
              onChange={event => onMemoryChange(event.target.checked)}/>Использовать правила в этом диалоге</label>
            <button type="button" className="button secondary" onClick={() => {close(); onManageMemory();}}>Мои правила</button>
          </>}
          {active?.id === 'legal' && onLegalPractice && <LegalPractice key={connected} busy={busy} onLaunch={draft => {close(); onLegalPractice(draft);}}/>}
          {active?.id === 'appearance' && <div className="dialog-appearance"><ThemeToggle/>{accountMenu}</div>}
        </section>
      </div>
    </div>
  </dialog>;
}
