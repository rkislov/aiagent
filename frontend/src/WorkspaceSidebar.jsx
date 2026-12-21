import {RecentStatus} from './HistoryProgress';
import React from 'react';
import {Archive, ChevronRight, CircleHelp, LayoutGrid, MessageSquare, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings2, ShieldCheck} from 'lucide-react';

export default function WorkspaceSidebar({
  mode, mobile, groups, onToggleGroup, navigation, page, busy, onNavigate, onResize, onClose,
  agents, activeAgent, onSelectAgent, onAddAgent, sessions, recent, session, onOpenSession, onNewChat, onSearch, onArchive,
}) {
  if (mode === 'closed') return null;
  const expanded = mode === 'expanded';
  const renderLinks = items => items.map(({id, icon: Icon, text}) =>
    <button key={id} className={page === id ? 'active' : ''} aria-current={page === id ? 'page' : undefined}
      aria-label={text} title={expanded ? undefined : text} disabled={busy && id !== 'operations' && id !== 'chat'} onClick={() => onNavigate(id)}>
      <Icon size={18} aria-hidden="true"/>{expanded && <span>{text}</span>}
    </button>);
  const work = navigation.filter(item => item.group === 'work');
  const management = navigation.filter(item => item.group === 'management');

  return <>
    {mobile && <button type="button" className="menu-backdrop" aria-label="Закрыть меню" onClick={onClose}/>}
    <aside id="workspace-sidebar" aria-label="Боковая панель" className={`workspace-sidebar floating-tile ${mode}`}>
      <div className="sidebar-brand-row">
        <div className="sidebar-brand"><img className="sidebar-emblem" src="/static/favicon.svg?v=20261209-workspace" alt={expanded ? '' : 'aiagent'}/>{expanded && <strong>aiagent<span>.</span></strong>}</div>
        {expanded && <button type="button" className="sidebar-resize" aria-label="Сузить панель" title="Сузить панель" onClick={onResize}><PanelLeftClose size={18}/></button>}
      </div>
      <button type="button" className="sidebar-new-chat" title="Новый диалог" aria-label="Новый диалог из боковой панели"
        onClick={onNewChat} disabled={busy}><Plus size={18} aria-hidden="true"/>{expanded && <span>Новый диалог</span>}</button>
      <div className="workspace-sidebar-scroll">
        <nav aria-label="Диалоги" className="workspace-nav">
          <button type="button" title="Поиск по диалогам" aria-label="Поиск по диалогам" onClick={onSearch} disabled={busy}>
            <Search size={18}/>{expanded && <span>Поиск по диалогам</span>}</button>
          <button type="button" title="Архив диалогов" aria-label="Архив диалогов" onClick={onArchive} disabled={busy}>
            <Archive size={18}/>{expanded && <span>Архив диалогов</span>}</button>
        </nav>
        {expanded ? <details className="sidebar-management sidebar-work" open={groups.work}
          onToggle={event => onToggleGroup('work', event.currentTarget.open)}>
          <summary><LayoutGrid size={17}/>Рабочее пространство<ChevronRight size={14} className="management-arrow"/></summary>
          <nav aria-label="Рабочее пространство" className="workspace-nav">{renderLinks(work)}</nav>
        </details> : <nav aria-label="Рабочее пространство" className="workspace-nav rail-management">{renderLinks(work)}</nav>}
        {expanded && <div className="sidebar-lists">
          <div className="sidebar-list-heading">
            <button aria-expanded={groups.dialogs} aria-controls="sidebar-dialog-list" onClick={() => onToggleGroup('dialogs')}><ChevronRight size={14}/>Недавние диалоги</button>
          </div>
          {groups.dialogs && <div id="sidebar-dialog-list" className="workspace-recents">
            <RecentStatus recent={recent}/>
            {sessions.map(item => <button key={item.id} title={item.title} disabled={busy} aria-current={item.id === session ? 'true' : undefined}
              onClick={() => onOpenSession(item)}><MessageSquare size={14}/><span>{item.title}</span></button>)}
            {recent.status === 'ready' && !sessions.length && <p>Здесь появятся ваши диалоги</p>}
          </div>}
          <div className="sidebar-list-heading">
            <button aria-expanded={groups.agents} aria-controls="sidebar-agent-list" onClick={() => onToggleGroup('agents')}><ChevronRight size={14}/>Мои агенты</button>
            <button aria-label="Добавить агента" title="Добавить агента" disabled={busy} onClick={onAddAgent}><Plus size={15}/></button>
          </div>
          {groups.agents && <div id="sidebar-agent-list" className="workspace-recents">
            {agents.map(item => <button key={item.name} title={item.label} aria-pressed={activeAgent === item.name} disabled={busy}
              onClick={() => onSelectAgent(item.name)}><item.icon size={14}/><span>{item.label}</span></button>)}
            {!agents.length && <p>Создайте первого агента</p>}
          </div>}
        </div>}
        {expanded ? <details className="sidebar-management" open={groups.management} onToggle={event => onToggleGroup('management', event.currentTarget.open)}>
          <summary><Settings2 size={17}/>Управление<ChevronRight size={14} className="management-arrow"/></summary>
          <nav aria-label="Управление" className="workspace-nav">{renderLinks(management)}</nav>
        </details> : <nav aria-label="Управление" className="workspace-nav rail-management">
          <button type="button" title="Управление" aria-label="Развернуть управление" onClick={() => {onToggleGroup('management', true); onResize();}}><Settings2 size={18}/></button>
        </nav>}
        <a className="sidebar-help" href="/static/guide.html" target="_blank" rel="noopener noreferrer"
          aria-label="Справка" title="Справка"><CircleHelp size={18} aria-hidden="true"/>{expanded && <span>Справка</span>}</a>
      </div>
      {expanded ? <div className="workspace-sidebar-footer"><ShieldCheck size={15}/>Личное пространство</div> :
        <button type="button" className="sidebar-resize rail-expand" aria-label="Развернуть панель" title="Развернуть панель" onClick={onResize}><PanelLeftOpen size={19}/></button>}
    </aside>
  </>;
}
