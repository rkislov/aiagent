import React, {useLayoutEffect, useRef, useState} from 'react';
import {ArrowDown} from 'lucide-react';

// Keep up with streaming text and late-loading images until the reader scrolls up.
export default function ChatScroll({session, empty, children}) {
  const scroller = useRef(null);
  const content = useRef(null);
  const following = useRef(true);
  const [showJump, setShowJump] = useState(false);

  function jump() {
    following.current = true;
    setShowJump(false);
    const el = scroller.current;
    el.scrollTop = el.scrollHeight;
  }

  useLayoutEffect(() => {
    if (empty) return;
    jump();
    const observer = new ResizeObserver(() => {
      if (following.current && scroller.current) jump();
    });
    observer.observe(scroller.current);
    observer.observe(content.current);
    return () => observer.disconnect();
  }, [session, empty]);

  function handleScroll(event) {
    const el = event.currentTarget;
    following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    setShowJump(!following.current);
  }

  return <>
    <div className="chat-scroll" ref={scroller} onScroll={empty ? undefined : handleScroll}>
      <div ref={content}>{children}</div>
    </div>
    {!empty && showJump && <div className="chat-jump">
      <button onClick={jump} type="button" aria-label="К последнему сообщению" title="К последнему сообщению">
        <ArrowDown size={18}/>
      </button>
    </div>}
  </>;
}
