import React, {useEffect,useId,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {Plus} from 'lucide-react';
import {useComposerPopup} from './useComposerPopup';

export default function ComposerAttachments({children,disabled}) {
  const [open,setOpen]=useState(false);
  const trigger=useRef(null),popup=useRef(null),id=useId();
  useComposerPopup(trigger,popup,open);
  function close() {
    setOpen(false);
    trigger.current?.focus({preventScroll:true});
  }
  useEffect(()=>{
    if(!open)return;
    if(disabled){setOpen(false);return;}
    function outside(e){
      if(!popup.current?.contains(e.target)&&!trigger.current?.contains(e.target))setOpen(false);
    }
    function escape(e){if(e.key==='Escape'){e.preventDefault();close();}}
    document.addEventListener('pointerdown',outside);
    document.addEventListener('focusin',outside);
    document.addEventListener('keydown',escape);
    popup.current.querySelector('button:enabled')?.focus({preventScroll:true});
    return ()=>{
      document.removeEventListener('pointerdown',outside);
      document.removeEventListener('focusin',outside);
      document.removeEventListener('keydown',escape);
    };
  },[open,disabled]);
  return <>
    <button ref={trigger} type="button" className="composer-tool attach-trigger" aria-label="Вложения" title="Вложения"
      aria-expanded={open} aria-controls={open?id:undefined} disabled={disabled} onClick={()=>setOpen(!open)}><Plus size={19}/></button>
    {open&&createPortal(<div ref={popup} id={id} className="composer-attachment-menu floating-tile" role="group"
      aria-label="Добавить вложение" onClick={e=>{if(e.target.closest('button:enabled'))close();}}>
      {children}
    </div>,document.body)}
  </>;
}
