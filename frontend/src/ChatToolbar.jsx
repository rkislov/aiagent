import {RecentStatus} from './HistoryProgress';
import React, {useEffect, useRef, useState} from 'react';
import {LockKeyhole, Clock3, Archive, ArchiveRestore, FolderPlus, History, Menu, MessageSquare, Plus, Search, SlidersHorizontal} from 'lucide-react';
import ChatSettings from './ChatSettings';

export function NavigationToggle({open, onToggle}) {
  const label = open ? 'Скрыть боковую панель' : 'Открыть боковую панель';
  return <button type="button" className="navigation-toggle flex shrink-0 items-center gap-1.5 rounded-xl"
    aria-label={label} title={label} aria-expanded={open} aria-controls="workspace-sidebar" onClick={onToggle}>
    <Menu size={17} aria-hidden="true"/><span>ai</span>
  </button>;
}

export default function ChatToolbar({
  auto, artifacts, onPrivateHistory, historyEnabled, onTemporary, reasoningModels, privateMode, project, onProject, onNewProjectChat, models, model, setModel, agents, connected, onAgent, busy, legacy, exchangeAccess, sources = [], selectedSources,
  onSources, onSettings, knowledgePicker, memoryEnabled, memoryBusy, onMemoryChange, onManageMemory,
  menuOpen, onToggleMenu, onNewChat, onOpenSession, onSearchHistory,
  sessions, recent, session, title, accountMenu, onLegalPractice, settingsSection, onOpenSettings, onCloseSettings,
  onOpenArchive, onToggleArchive, archived,
}) {
  const [panel, setPanel] = useState(null);
  const toolbar = useRef(null);
  const triggers = useRef({});
  const agent = agents.find(item => item.name === connected);

  useEffect(() => {
    if (!panel) return;
    function outside(event) {
      if (!toolbar.current?.contains(event.target)) setPanel(null);
    }
    function escape(event) {
      if (event.key === 'Escape') {
        setPanel(null);
        triggers.current[panel]?.focus();
      }
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [panel]);

  function toggle(next) {
    setPanel(current => current === next ? null : next);
  }

  return <header className="chat-header floating-tile relative flex flex-wrap items-center gap-2.5 rounded-2xl" ref={toolbar}>
    <NavigationToggle open={menuOpen} onToggle={onToggleMenu}/>
    <div className="chat-heading min-w-0 flex-1">
      <h1 title={title}>{title || (legacy ? 'Диалог агента' : 'Новый диалог')}</h1>
      {project?<button className="project-label" onClick={onProject} disabled={busy} title="Открыть проекты">{project.title} · {privateMode?'Контекст отключён':agent?.display_name||'Проект'}</button>:
        <p>{privateMode ? 'Приватный режим' : agent?.display_name || 'Ассистент'}</p>}
    </div>
    <div className="chat-header-actions flex flex-wrap items-center gap-1.5">
      {artifacts}
      {project&&!privateMode&&<button type="button" disabled={busy} className="chat-toolbar-button" aria-label="Новый диалог в проекте" title="Новый диалог в проекте" onClick={onNewProjectChat}><FolderPlus size={17}/><span>В проекте</span></button>}
      <button type="button" disabled={busy} className="chat-toolbar-button" aria-label="Временный чат" title="Временный чат на один час"
        onClick={()=>{setPanel(null);onTemporary();}}><Clock3 size={17}/><span>Временный чат</span></button>
      {privateMode && onPrivateHistory ? <button type="button" className="chat-toolbar-button" disabled={busy}
        title={historyEnabled ? 'Приватная история сохраняется в этом браузере' : 'Включить или открыть приватную историю'}
        aria-label="Приватная история" aria-haspopup="dialog" onClick={() => {setPanel(null); onPrivateHistory();}}>
        <LockKeyhole size={17}/><span>{historyEnabled ? 'История включена' : 'История'}</span>
      </button> : <button type="button" className="chat-toolbar-button" title="История диалогов" aria-label="История диалогов"
        aria-expanded={panel === 'history'} aria-controls="chat-history" ref={node => {triggers.current.history = node;}}
        onClick={() => toggle('history')}><History size={17}/><span>История</span></button>}
      <button type="button" className="chat-toolbar-button" title="Настройки диалога" aria-label="Настройки диалога"
        aria-haspopup="dialog" aria-expanded={!!settingsSection} aria-controls="chat-settings"
        onClick={() => {setPanel(null); onOpenSettings('assistant');}}><SlidersHorizontal size={17}/><span>Настройки</span></button>
      {session && onToggleArchive && <button type="button" className="chat-toolbar-button" disabled={busy}
        aria-label={archived ? 'Вернуть диалог из архива' : 'Архивировать диалог'}
        title={archived ? 'Вернуть диалог из архива' : 'Архивировать диалог'} onClick={onToggleArchive}>
        {archived ? <ArchiveRestore size={17}/> : <Archive size={17}/>}
      </button>}
      <button type="button" className="button primary chat-new-button" aria-label="Новый диалог"
        title={privateMode && !historyEnabled ? "Новый диалог. Приватная история выключена." : "Новый диалог"}
        disabled={busy} onClick={() => {setPanel(null); onNewChat();}}><Plus size={18} aria-hidden="true"/><span>Новый диалог</span></button>
    </div>
    {panel === 'history' && <section id="chat-history" className="chat-popover floating-tile" aria-label="Недавние диалоги">
      <h2>Недавние диалоги</h2>
      <button type="button" className="button secondary" disabled={busy}
        onClick={() => {setPanel(null); onSearchHistory();}}><Search size={16}/>Поиск по диалогам</button>
      <button type="button" className="button secondary" onClick={() => {setPanel(null); onOpenArchive();}}><Archive size={16}/>Архив</button>
      {onPrivateHistory && <button type="button" className="button secondary" disabled={busy}
        onClick={() => {setPanel(null); onPrivateHistory();}}><LockKeyhole size={16}/>Приватная история</button>}
      <div className="chat-history-list">
        <RecentStatus recent={recent}/>
        {sessions.map(item => <button key={item.id} title={item.title} aria-current={item.id === session ? 'true' : undefined}
          disabled={busy} onClick={() => {setPanel(null); onOpenSession(item);}}><MessageSquare size={16}/><span>{item.title}</span></button>)}
        {recent.status === 'ready' && !sessions.length && <p>Здесь появятся ваши диалоги</p>}
      </div>
    </section>}
    {settingsSection && <ChatSettings privateMode={privateMode} initialSection={settingsSection} onClose={onCloseSettings}
      {...{auto, reasoningModels, models, model, setModel, agents, connected, onAgent, busy, legacy, exchangeAccess, sources, selectedSources, onSources, onSettings,
        knowledgePicker, memoryEnabled, memoryBusy, onMemoryChange, onManageMemory, accountMenu, onLegalPractice}}/>}
  </header>;
}
