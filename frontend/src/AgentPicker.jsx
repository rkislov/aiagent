import React, {useEffect, useId, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {AtSign, BookOpen, Bot, Check, NotebookText, Search, UsersRound, X} from 'lucide-react';
import {guideAt, guideChoices, matchAgents, maxGuides, mentionAt, removeMention} from './agent-mention';
import {useComposerPopup} from './useComposerPopup';

function GuideOption({guide}) {
  const Icon=guide.author?UsersRound:guide.builtin?BookOpen:NotebookText;
  const source=guide.author?'Команда · '+guide.author:guide.builtin?'Встроенный':'Личный';
  return <>
    <span className="agent-picker-icon"><Icon size={17} aria-hidden="true"/></span>
    <div>
      <div className="guide-option-title">
        <strong title={guide.name}>{guide.title||guide.name}</strong>
        <span title={source}>{source}</span>
      </div>
      <small title={guide.description}>{guide.description}</small>
    </div>
  </>;
}

// Inline completion keeps focus in the message. Opening from Tools uses a
// separate search field so browsing the catalog never modifies the draft.
export function useAgentPicker({field, agents, current, plainModel, disabled, input, setInput, onAgent,
  guides=null, selectedGuides=[], onGuide}) {
  const popup=useRef(null), list=useRef(null), id=useId();
  const [picker,setPicker]=useState(null);
  const [pending,setPending]=useState(false);
  const guide=!!picker?.guide;
  const open=!!picker&&!disabled&&!pending&&picker.draft===input&&(!guide||!!guides);
  const inline=open&&!!picker.mention;
  const query=picker?.query||'';
  const {items:matches,empty}=useMemo(()=>{
    if(!open)return {items:[]};
    if(guide)return guideChoices(guides,query,selectedGuides);
    return {items:matchAgents(agents,query),empty:agents.length?'Агент не найден. Попробуйте другое имя.':'Пока нет доступных агентов.'};
  },[open,guide,guides,selectedGuides,agents,query]);
  const index=Math.min(picker?.index||0,matches.length-1);
  const selected=matches[index];
  useComposerPopup(field,popup,open);
  useEffect(()=>{
    if(!open){setPicker(null);return;}
    function dismiss(event) {
      if(popup.current?.contains(event.target) || (inline&&event.target===field.current))return;
      setPicker(null);
    }
    document.addEventListener('pointerdown',dismiss);
    document.addEventListener('focusin',dismiss);
    return ()=>{
      document.removeEventListener('pointerdown',dismiss);
      document.removeEventListener('focusin',dismiss);
    };
  },[open,inline,field]);
  useLayoutEffect(()=>{
    if(!open||!selected)return;
    const box=list.current, option=box.children[index];
    const y=option.getBoundingClientRect().top-box.getBoundingClientRect().top;
    if(y<0)box.scrollTop+=y;
    else if(y+option.offsetHeight>box.clientHeight)box.scrollTop+=y+option.offsetHeight-box.clientHeight;
  },[index,open,selected,query]);
  function suggest(el) {
    if(disabled||pending)return;
    const mention=el.selectionStart===el.selectionEnd&&(
      mentionAt(el.value,el.selectionStart)||(guides&&guideAt(el.value,el.selectionStart)));
    setPicker(mention?{mention,guide:mention.trigger==='$',query:mention.query,draft:el.value,index:0}:null);
  }
  function browse() {
    if(!disabled&&!pending)setPicker({draft:input,query:'',index:0});
  }
  function browseGuides() {
    if(guides&&!disabled&&!pending)setPicker({draft:input,query:'',index:0,guide:true});
  }
  function close() {
    setPicker(null);
    field.current?.focus({preventScroll:true});
  }
  function finish(textarea,token) {
    if(!textarea||field.current!==textarea)return;
    const next=token?removeMention(input,token):null;
    if(next)setInput(text=>text===input?next.text:text);
    requestAnimationFrame(()=>{
      if(field.current!==textarea)return;
      textarea.focus({preventScroll:true});
      if(next&&textarea.value===next.text)textarea.setSelectionRange(next.caret,next.caret);
    });
  }
  async function choose(name) {
    if(disabled||pending)return;
    const textarea=field.current;
    const token=inline&&!guide?picker.mention:null;
    setPicker(null);
    setPending(true);
    try {
      // Switching from an old single-agent conversation can require an import.
      const ok=name===current||await onAgent(name);
      if(ok)finish(textarea,token);
    } finally {setPending(false);}
  }
  function accept(name) {
    if(!open)return;
    if(!guide)return void choose(name);
    if(!onGuide(name))return;
    setPicker(null);
    finish(field.current,picker.mention);
  }
  function keyDown(event) {
    if(!open||event.nativeEvent.isComposing)return false;
    const key=event.key;
    if(key==='Escape')close();
    else if(key==='ArrowDown'||key==='ArrowUp'){
      if(matches.length)setPicker({...picker,index:(index+(key==='ArrowDown'?1:-1)+matches.length)%matches.length});
    } else if((key==='Enter'||key==='Tab'&&inline&&selected)&&!event.shiftKey){
      if(selected)accept(selected.name);
      else if(inline)close();
    } else return false;
    event.preventDefault();
    event.stopPropagation();
    return true;
  }
  const controls={
    'aria-controls':id,'aria-autocomplete':'list',
    'aria-activedescendant':selected?id+'-'+index:undefined,
  };
  const editorProps={
    ...(inline?controls:{}),
    onChange:event=>{
      const el=event.target;
      setInput(el.value);
      if(event.nativeEvent.isComposing)setPicker(null);
      else suggest(el);
    },
    onCompositionEnd:event=>suggest(event.target),
    onClick:event=>suggest(event.target),
    onKeyUp:event=>{
      if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key))suggest(event.target);
    },
  };
  const noun=guide?'навыка':'агента';
  const content=open&&createPortal(
    <div ref={popup} className={'agent-picker'+(guide?' guide-picker':'')}>
      {inline?<div className="agent-picker-caption">
        {guide?<BookOpen size={15}/>:<AtSign size={15}/>}Выберите {guide?'навык':'агента'}{matches.length>0&&' · '+matches.length}
        <span>↑ ↓ · Enter</span>
      </div>:<div className="agent-picker-search">
        <Search size={16}/>
        <input type="search" autoFocus role="combobox" aria-expanded="true" {...controls}
          aria-label={'Поиск '+noun} placeholder={guide?'Найти навык':'Найти агента'} value={query} onKeyDown={keyDown}
          onChange={event=>setPicker({...picker,index:0,query:event.target.value})}/>
        <button type="button" onClick={close} aria-label={'Закрыть выбор '+noun}><X size={15}/></button>
      </div>}
      <div className="agent-picker-items" role="listbox" aria-label={guide?'Навыки чата':'Агенты чата'} id={id} ref={list}>
        {matches.map((item,i)=>{
          const option={role:'option',id:id+'-'+i,'aria-selected':i===index,
            onMouseDown:event=>event.preventDefault(),onClick:()=>accept(item.name)};
          if(guide)return <div key={item.name} {...option}><GuideOption guide={item}/></div>;
          const shared=item.name.startsWith('shared_');
          const Icon=shared?UsersRound:Bot;
          const name=item.display_name||item.name;
          const model=shared?plainModel:item.model;
          return <div key={item.name} {...option} aria-label={name+' · '+(shared?'Общий · ':'')+item.name}>
            <span className="agent-picker-icon"><Icon size={17}/></span>
            <div><strong title={name}>{name}</strong>
              <small title={item.name+' · '+model}>{shared&&'Общий · '}@{item.alias||item.name} · {model}</small>
            </div>
            {item.name===current&&<Check size={17} aria-label="Подключён"/>}
          </div>;
        })}
      </div>
      {!matches.length&&<p role="status">{empty}</p>}
      {guide&&matches.length>0&&<div className="guide-picker-note">
        <span>Инструкция только для этого запроса. Права агента не меняются.</span>
        <span>Выбрано {selectedGuides.length} из {maxGuides}</span>
      </div>}
    </div>,document.body
  );
  return {editorProps,content,browse,browseGuides,choose,keyDown,pending};
}
