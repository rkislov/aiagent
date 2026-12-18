import React, {useEffect, useId, useLayoutEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {Bot, ChevronLeft, ChevronRight, Globe, Layers, Library, NotebookText, SlidersHorizontal, UsersRound} from 'lucide-react';
import {ARTIFACT_NAMES} from './artifact-content';
import {artifactIcons} from './ArtifactIcons';
import {useComposerPopup} from './useComposerPopup';

export default function ComposerTools({disabled, privateMode, allowTeam, web, webBusy, setWeb, team,
  setTeam, openPrompts, openAgents, openGuides, activeAgent, chooseFormat}) {
  const [open, setOpen] = useState(false);
  const [formats, setFormats] = useState(false);
  const trigger = useRef(null), menu = useRef(null), startLast = useRef(false);
  const id = useId();
  const active = !privateMode && (web || (allowTeam && team));
  const visible = open && !disabled;
  useComposerPopup(trigger, menu, visible);

  function items() {
    return [...menu.current.querySelectorAll('button:enabled')];
  }
  useLayoutEffect(() => {
    if (!visible) {setFormats(false);return;}
    const options = items();
    options[startLast.current ? options.length-1 : 0]?.focus();
  }, [visible, formats]);
  useEffect(() => {
    if (disabled) setOpen(false);
    if (!visible) return;
    function outside(event) {
      if (!menu.current?.contains(event.target) && !trigger.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
    };
  }, [visible, disabled]);

  function close() {
    setOpen(false);
    trigger.current?.focus({preventScroll:true});
  }
  function navigate(event) {
    if (event.key === 'Tab') {
      // Let the browser continue from the trigger in the composer, not the portal.
      close();
      return;
    }
    if (!['Escape','ArrowDown','ArrowUp','Home','End'].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Escape') return formats ? setFormats(false) : close();
    const options = items(), index = options.indexOf(event.target);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length-1 :
      (index + (event.key === 'ArrowUp' ? -1 : 1) + options.length) % options.length;
    options[next]?.focus();
  }
  return <>
    <button ref={trigger} type="button" className="composer-tool composer-tools-toggle" disabled={disabled}
      aria-label="Инструменты" title="Инструменты" aria-haspopup="menu" aria-expanded={visible}
      aria-controls={visible ? id : undefined} onClick={() => {startLast.current=false;setOpen(!open);}}
      onKeyDown={event => {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
        event.preventDefault();
        startLast.current = event.key === 'ArrowUp';
        setOpen(true);
      }}>
      <SlidersHorizontal size={17} aria-hidden="true"/><span>Инструменты</span>
      {active && <i aria-hidden="true"/>}
    </button>
    {visible && createPortal(
      <div ref={menu} className="composer-tools-menu" id={id} role="menu" aria-label="Инструменты" onKeyDown={navigate}>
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
          onClick={()=>{startLast.current=false;setFormats(true);}}>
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
      </div>, document.body)}
  </>;
}
