import {useEffect, useId, useLayoutEffect, useRef, useState} from 'react';
import {useComposerPopup} from './useComposerPopup';

// Share positioning, focus and keyboard navigation across composer menus.
export function useComposerMenu(disabled, submenu = false, back, focusKey) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null), menu = useRef(null), startLast = useRef(false);
  const id = useId();
  const visible = open && !disabled;
  useComposerPopup(trigger, menu, visible);

  function items() {
    return [...menu.current.querySelectorAll('button:enabled')];
  }
  useLayoutEffect(() => {
    if (!visible) return;
    const options = items();
    const selected = menu.current.querySelector('[role="menuitemradio"][aria-checked="true"]');
    (startLast.current ? options.at(-1) : selected || options[0])?.focus();
    startLast.current = false;
  }, [visible, submenu, focusKey]);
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
    if (event.key === 'Escape') return submenu ? back() : close();
    const options = items(), index = options.indexOf(event.target);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length-1 :
      (index + (event.key === 'ArrowUp' ? -1 : 1) + options.length) % options.length;
    options[next]?.focus();
  }
  return {
    visible, close,
    // A modal dialog makes elements outside it inert.
    target: visible ? trigger.current?.closest('dialog') || document.body : null,
    triggerProps: {
      ref:trigger, type:'button', disabled, 'aria-haspopup':'menu', 'aria-expanded':visible,
      'aria-controls':visible ? id : undefined, onClick:()=>setOpen(!open),
      onKeyDown(event) {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
        event.preventDefault();
        startLast.current = event.key === 'ArrowUp';
        setOpen(true);
      },
    },
    menuProps: {ref:menu, id, role:'menu', onKeyDown:navigate},
  };
}
