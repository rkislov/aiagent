import {APP_ORIGIN, documentsInCase, fetchAct, parseCourtUrl} from './court.mjs';

chrome.runtime.onConnectExternal.addListener(port => {
  if (port.name !== 'aiagent-kad-v1' || port.sender?.origin !== APP_ORIGIN || !port.sender.tab?.id) {
    port.disconnect();
    return;
  }
  let target, browserTab, reportedUrl, selected, running, closed = false, revision = 0;
  let candidates = [];
  const lifetime = new AbortController();
  function publish(payload) {
    if (closed) return;
    try {port.postMessage(payload);}
    catch {stop();}
  }

  function stop() {
    if (closed) return;
    closed = true;
    lifetime.abort();
    chrome.tabs.onUpdated.removeListener(updated);
    chrome.tabs.onRemoved.removeListener(removed);
  }

  async function inspect() {
    if (closed || !browserTab || running) return;
    const revisionAtStart = revision;
    running = true;
    try {
      const tab = await chrome.tabs.get(browserTab);
      if (closed || revisionAtStart !== revision || tab.status !== 'complete') return;
      const visible = parseCourtUrl(tab.url);
      if (!visible || visible.caseId !== target.caseId ||
          (target.kind === 'pdf' && visible.url !== target.url) ||
          (selected && visible.url !== selected.url)) {
        publish({status: 'manual'});
        return;
      }
      if (visible.kind === 'card') {
        const [view] = await chrome.scripting.executeScript({
          target: {tabId: browserTab},
          func: () => Array.from(document.querySelectorAll('a[href]')).slice(0, 5000).map(anchor => ({
            url: anchor.href, title: (anchor.innerText || anchor.title || '').slice(0, 140),
          })),
        });
        if (closed || revisionAtStart !== revision) return;
        candidates = documentsInCase(view?.result ?? [], target.caseId);
        publish(candidates.length ? {status: 'choose', candidates} : {status: 'manual'});
        return;
      }
      if (visible.url === reportedUrl) return;
      const [preview] = await chrome.scripting.executeScript({
        target: {tabId: browserTab},
        func: () => document.contentType === 'application/pdf' || !!document.querySelector('embed[type="application/pdf"]'),
      }).catch(() => []); // Chrome's built-in PDF viewer may not allow script injection.
      if (closed || revisionAtStart !== revision) return;
      if (preview?.result === false) {
        publish({status: 'manual'});
        return;
      }
      reportedUrl = visible.url;
      publish({status: 'reading'});
      const result = await fetchAct(visible, AbortSignal.any([lifetime.signal, AbortSignal.timeout(20000)]));
      if (closed || revisionAtStart !== revision) return;
      publish(result);
      if (result.status === 'ready') stop();
    } catch (error) {
      if (!closed && revisionAtStart === revision) publish({status: 'error', error: 'Chrome не смог прочитать ответ КАД. Проверьте открытую вкладку.'});
    } finally {
      running = false;
      if (!closed && revisionAtStart !== revision) void inspect();
    }
  }

  function updated(tabId, change) {
    if (tabId !== browserTab) return;
    if (change.status === 'loading') {
      revision++;
      reportedUrl = null;
    }
    if (change.status === 'complete') void inspect();
  }

  function removed(tabId) {
    if (tabId !== browserTab) return;
    publish({status: 'error', error: 'Вкладка КАД закрыта.'});
    stop();
  }

  async function handle(message) {
    if (closed) return;
    if (message?.type === 'open' && !target) {
      target = parseCourtUrl(message.url);
      if (!target) {
        publish({status: 'error', error: 'Нужна HTTPS-ссылка на карточку дела или PDF акта КАД.'});
        stop();
        return;
      }
      const tab = await chrome.tabs.create({url: target.url, active: true, openerTabId: port.sender.tab.id});
      if (closed) return;
      browserTab = tab.id;
      publish({status: 'opened'});
      void inspect();
    } else if (message?.type === 'retry' && browserTab && !running) {
      reportedUrl = null;
      void inspect();
    } else if (message?.type === 'select' && browserTab && candidates.some(item => item.url === message.url)) {
      selected = parseCourtUrl(message.url);
      candidates = [];
      publish({status: 'opened'});
      await chrome.tabs.update(browserTab, {url: selected.url, active: true});
    }
  }

  chrome.tabs.onUpdated.addListener(updated);
  chrome.tabs.onRemoved.addListener(removed);
  port.onDisconnect.addListener(stop);
  port.onMessage.addListener(message => {void handle(message).catch(() => {
    publish({status: 'error', error: 'Не удалось открыть выбранный акт в Chrome.'});
    stop();
  });});
  publish({status: 'connected'});
});
