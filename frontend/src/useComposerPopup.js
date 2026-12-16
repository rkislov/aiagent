import {useLayoutEffect} from 'react';

// Portal the popup to document.body so the scrolling chat cannot crop it.
// Its CSS can cap --popup-height and --popup-width further for long lists.
export function useComposerPopup(anchorRef, popupRef, open) {
  useLayoutEffect(() => {
    const anchor = anchorRef.current, popup = popupRef.current;
    if (!open || !anchor || !popup) return;
    const viewport = window.visualViewport;
    const composer = anchor.closest('.composer');
    const margin = 10, gap = 7;
    Object.assign(popup.style, {position:'fixed', right:'auto', bottom:'auto'});
    function place() {
      // The software keyboard can shrink and offset the visible viewport.
      const left = (viewport?.offsetLeft || 0) + margin;
      const top = (viewport?.offsetTop || 0) + margin;
      const width = Math.max(0, (viewport?.width || document.documentElement.clientWidth) - margin*2);
      const height = Math.max(0, (viewport?.height || window.innerHeight) - margin*2);
      const rect = anchor.getBoundingClientRect();
      // Keep the entire draft readable when there is room. For a tall
      // composer the trigger itself is the fallback on a short screen.
      const frame = composer?.getBoundingClientRect() || rect;
      const bounds = Math.max(frame.top-top, top+height-frame.bottom) >= 158 ? frame : rect;
      const above = bounds.top - gap - top, below = top + height - bounds.bottom - gap;
      const up = above >= below;
      const room = Math.min(height, Math.max(120, up ? above : below));
      popup.style.setProperty('--popup-width', width+'px');
      popup.style.setProperty('--popup-height', room+'px');
      const x = Math.min(rect.left, left + width - popup.offsetWidth);
      const y = up ? bounds.top - gap - popup.offsetHeight : bounds.bottom + gap;
      popup.style.left = Math.max(left, x)+'px';
      popup.style.top = Math.max(top, Math.min(y, top + height - popup.offsetHeight))+'px';
    }
    function onScroll(event) {
      if (event.target !== window && popup.contains(event.target)) return;
      place();
    }
    place();
    const observer = new ResizeObserver(place);
    observer.observe(anchor);
    if(composer)observer.observe(composer);
    observer.observe(popup);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', onScroll, true);
    viewport?.addEventListener('resize', place);
    viewport?.addEventListener('scroll', place);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', onScroll, true);
      viewport?.removeEventListener('resize', place);
      viewport?.removeEventListener('scroll', place);
    };
  }, [open, anchorRef, popupRef]);
}
