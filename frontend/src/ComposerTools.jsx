import React, {useEffect, useState} from 'react';
import {createPortal} from 'react-dom';
import {Bot, ChevronLeft, ChevronRight, Globe, Layers, Library, NotebookText, SlidersHorizontal, UsersRound} from 'lucide-react';
import {ARTIFACT_NAMES} from './artifact-content';
import {artifactIcons} from './ArtifactIcons';
import {useComposerMenu} from './useComposerMenu';

export default function ComposerTools({disabled, privateMode, allowTeam, web, webBusy, setWeb, team,
  setTeam, openPrompts, openAgents, openGuides, activeAgent, chooseFormat}) {
  const [formats, setFormats] = useState(false);
  const active = !privateMode && (web || (allowTeam && team));
  const {visible, close, target, triggerProps, menuProps} = useComposerMenu(disabled, formats, ()=>setFormats(false));
  useEffect(()=>{ if (!visible) setFormats(false); }, [visible]);
  return <>
    <button {...triggerProps} className="composer-tool composer-tools-toggle" aria-label="Инструменты" title="Инструменты">
      <SlidersHorizontal size={17} aria-hidden="true"/><span>Инструменты</span>
      {active && <i aria-hidden="true"/>}
    </button>
    {visible && createPortal(
      <div {...menuProps} className="composer-tools-menu" aria-label="Инструменты">
        {formats && chooseFormat ? <>
          <button type="button" role="menuitem" tabIndex={-1} onClick={()=>setFormats(false)}>
            <ChevronLeft size={17}/>Формат артефакта
          </button>
          <div role="separator"/>
          {Object.entries(ARTIFACT_NAMES).map(([kind,label])=>{
            const Icon = artifactIcons[kind];
            return <button key={kind} type="button" role="menuitem" tabIndex={-1}
              onClick={()=>{close();chooseFormat(kind);}}><Icon size={17}/>{label}</button>;
          })}
        </> : <>
        {!privateMode && <button type="button" role="menuitem" tabIndex={-1} aria-label="Выбрать агента" disabled={webBusy}
          onClick={() => {close();openAgents();}}>
          <Bot size={17}/><span>Выбрать агента{activeAgent && <small title={activeAgent}>{activeAgent}</small>}</span>
          <kbd aria-hidden="true">@</kbd>
        </button>}
        {!privateMode && <button type="button" role="menuitem" tabIndex={-1} aria-label="Добавить навык" disabled={webBusy}
          onClick={() => {close();openGuides();}}>
          <NotebookText size={17}/><span>Добавить навык<small>Только для этого запроса</small></span><kbd aria-hidden="true">$</kbd>
        </button>}
        <button type="button" role="menuitem" tabIndex={-1} aria-label="Библиотека промптов" onClick={() => {close();openPrompts();}}>
          <Library size={17}/><span>Библиотека промптов</span><kbd aria-hidden="true">/</kbd>
        </button>
        {chooseFormat && <button type="button" role="menuitem" tabIndex={-1} aria-label="Создать артефакт"
          onClick={()=>setFormats(true)}>
          <Layers size={17}/><span>Создать артефакт<small>Таблица, диаграмма, слайды…</small></span><ChevronRight size={15}/>
        </button>}
        {!privateMode && <>
          <div role="separator"/>
          <button type="button" role="menuitemcheckbox" tabIndex={-1} aria-checked={web} disabled={webBusy}
            aria-label="Веб-поиск и чтение страниц, GitHub и GitLab" title="Веб-поиск, чтение страниц и публичных репозиториев GitHub и GitLab"
            onClick={() => {close();setWeb(!web);}}>
            <Globe size={17}/><span>Веб-поиск<small>Страницы, GitHub и GitLab</small></span><i aria-hidden="true"/>
          </button>
          {allowTeam && <button type="button" role="menuitemcheckbox" tabIndex={-1} aria-checked={team}
            aria-label="Командная проверка договора" title="Командная проверка договора"
            onClick={() => {close();setTeam(!team);}}>
            <UsersRound size={17}/><span>Проверка договора<small>Команда агентов</small></span><i aria-hidden="true"/>
          </button>}
        </>}
        </>}
      </div>, target)}
  </>;
}
