import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Loader2, RotateCw} from 'lucide-react';

export function useRecentHistory(api, busy, workspace) {
  const [sessions, setSessions] = useState([]);
  const [status, setStatus] = useState('loading');
  const request = useRef(null);
  const wasBusy = useRef(false);
  const agents = useRef(null);

  const reload = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setStatus('loading');
    const timer = setTimeout(() => {
      if (!controller.signal.aborted) {
        controller.abort();
        setStatus('error');
      }
    }, 20000);
    try {
      const rows = await api('/conversations', {signal:controller.signal, cache:'no-store', priority:'high'});
      if (controller.signal.aborted) return;
      setSessions(rows);
      setStatus('ready');
    } catch {
      if (!controller.signal.aborted) setStatus('error');
    } finally {
      clearTimeout(timer);
    }
  }, [api]);

  useEffect(() => {
    reload();
    return () => request.current?.abort();
  }, [reload]);

  useEffect(() => {
    // The first workspace response describes the same agents as the initial request.
    const names = workspace.current_user === undefined ? null : JSON.stringify(workspace.agents.map(item => item.name));
    const changed = agents.current !== null && names !== agents.current;
    agents.current = names;
    if (changed) setSessions([]);
    if (changed || (wasBusy.current && !busy)) reload();
    wasBusy.current = busy;
  }, [workspace, busy, reload]);

  return {sessions, setSessions, status, reload};
}

export function HistoryProgress({children, skeleton = false, onCancel}) {
  return <div className="history-progress">
    <div className="history-progress-line">
      <Loader2 className="history-progress-icon" size={16} aria-hidden="true"/>
      <span role="status">{children}</span>
      {onCancel && <button type="button" onClick={onCancel}>Отмена</button>}
    </div>
    {skeleton && <div className="history-placeholders" aria-hidden="true"><i/><i/><i/></div>}
  </div>;
}

export function RecentStatus({recent}) {
  if (recent.status === 'loading') return <HistoryProgress skeleton={!recent.sessions.length}>
    {recent.sessions.length ? 'Обновляю список…' : 'Загружаю диалоги…'}
  </HistoryProgress>;
  if (recent.status === 'error') return <div className="history-progress">
    <div className="history-progress-line">
      <span role="alert">Не удалось загрузить историю</span>
      <button type="button" onClick={recent.reload}><RotateCw size={14} aria-hidden="true"/>Повторить</button>
    </div>
  </div>;
  return null;
}
