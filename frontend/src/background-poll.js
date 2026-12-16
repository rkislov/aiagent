import {useCallback, useEffect, useRef, useState} from 'react';
import {chatRetryAt} from './api-response.js';

export const approvals = {
  path: '/confirmations', offset: 100,
  interval: rows => rows.length ? 10000 : 30000,
};
export const continuations = {
  path: '/chat/continuations', offset: 800,
  interval: rows => rows.some(row => !row.done) ? 6000 : 45000,
};

// Keep cooldowns through component remounts and temporary/private chat toggles.
// Both lists use the same proxy, so a 429 pauses both, including manual refresh hints.
const clients = new WeakMap();
const jitter = ms => Math.floor(Math.random() * ms);

export function watchRows(api, {path, offset, interval}, onRows) {
  if (!clients.has(api)) clients.set(api, {next: 0});
  const client = clients.get(api);
  const lane = client[path] ??= {next: 0, failures: 0};
  let timer, request, changed = false, stopped = false;
  const awake = () => !stopped && !document.hidden && navigator.onLine !== false;
  const earliest = () => Math.max(client.next, lane.next, chatRetryAt) - Date.now();

  function schedule(delay) {
    clearTimeout(timer);
    if (!awake() || request) return;
    timer = setTimeout(load, Math.min(2147483647, Math.max(delay, earliest())));
  }
  async function load() {
    if (!awake() || request) return;
    // Chat or the other list may have been throttled while this timer was waiting.
    if (earliest() > 0) return schedule(offset);
    client.next = Date.now() + 500;
    lane.next = Date.now() + 1200;
    changed = false;
    const controller = new AbortController();
    request = controller;
    let delay = offset;
    try {
      const rows = await api(path, {signal: controller.signal, cache: 'no-store'});
      if (controller.signal.aborted) return;
      delay = interval(rows);
      lane.failures = 0;
      if (!changed) onRows(rows);
    } catch (error) {
      if (controller.signal.aborted) return;
      const limited = error?.status === 429;
      const base = limited ? 60000 : error?.retryable === false ? 300000 : 15000;
      const backoff = Math.min(300000, base * 2 ** Math.min(lane.failures++, 5));
      lane.next = Date.now() + Math.max(backoff, error?.retryAfterMs || 0) + jitter(backoff / 5);
      if (limited) client.next = Math.max(client.next, lane.next);
    } finally {
      if (request === controller) {
        request = null;
        schedule(changed ? offset : delay + jitter(delay / 10));
      }
    }
  }
  function refresh() {
    // If a decision landed during a GET, discard its stale result and fetch once.
    changed = true;
    schedule(offset + jitter(250));
  }
  function pause() {
    clearTimeout(timer);
    request?.abort();
    request = null;
  }
  function visibility() {
    if (!awake()) pause();
    else schedule(offset + jitter(250));
  }
  document.addEventListener('visibilitychange', visibility);
  window.addEventListener('offline', pause);
  window.addEventListener('online', visibility);
  visibility();
  return {refresh, stop() {
    stopped = true;
    pause();
    document.removeEventListener('visibilitychange', visibility);
    window.removeEventListener('offline', pause);
    window.removeEventListener('online', visibility);
  }};
}

export function useBackgroundRows(api, config, enabled = true) {
  const [rows, setRows] = useState([]);
  const poll = useRef(null);
  useEffect(() => {
    if (!enabled) {setRows([]); return;}
    poll.current = watchRows(api, config, setRows);
    return () => {poll.current.stop(); poll.current = null;};
  }, [api, config, enabled]);
  const refresh = useCallback(() => poll.current?.refresh(), []);
  return [rows, setRows, refresh];
}
