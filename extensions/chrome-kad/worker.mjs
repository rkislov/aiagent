import {APP_ORIGIN, MAX_PDF, documentsInCase, fetchAct, parseCourtUrl, sameAct} from './court.mjs';

chrome.runtime.onConnectExternal.addListener(port => {
  if (port.name !== 'aiagent-kad-v1' || port.sender?.origin !== APP_ORIGIN || !port.sender.tab?.id) {
    port.disconnect();
    return;
  }
  let target, browserTab, selected, running, closed = false, revision = 0;
  let candidates = [];
  function publish(payload) {
    if (closed) return;
    try {port.postMessage(payload);}
    catch {stop();}
  }

  function stop() {
    if (closed) return;
    closed = true;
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
      const cardMatches = target.kind === 'lookup' ? visible?.kind === 'card' || visible?.number === target.number :
        visible?.caseId === target.caseId;
      if (!visible || !cardMatches || new URL(visible.url).origin !== new URL(target.url).origin ||
          (visible.kind === 'pdf' && !sameAct(visible, selected ?? target))) {
        publish({status: 'manual'});
        return;
      }
      if (visible.kind !== 'pdf') {
        const [view] = await chrome.scripting.executeScript({
          target: {tabId: browserTab},
          func: () => {
            for (const dialog of document.querySelectorAll('dialog[open], [role="dialog"], [aria-modal="true"]')) {
              const heading = dialog.querySelector('h1,h2,h3,[role="heading"]')?.textContent || '';
              if (!/обновлени[ея]/i.test(heading) || !/систем|платформ|картотек|сервис/i.test(heading) ||
                  /captcha|капч|подтвердите|проверка/i.test(dialog.innerText)) continue;
              dialog.querySelector('button[aria-label="Закрыть"], button[title="Закрыть"], button[aria-label="Close"]')?.click();
            }
            return Array.from(document.querySelectorAll('a[href]')).slice(0, 5000).map(anchor => ({
              url: anchor.href, title: (anchor.innerText || anchor.title || '').slice(0, 140),
            }));
          },
        });
        if (closed || revisionAtStart !== revision) return;
        candidates = documentsInCase(view?.result ?? [], target);
        if (!candidates.length) {
          publish({status: 'manual'});
          return;
        }
        if (!selected) {
          publish({status: 'choose', candidates});
          return;
        }
        publish({status: 'reading'});
        const [download] = await chrome.scripting.executeScript({
          target: {tabId: browserTab}, func: fetchAct, args: [selected.url, MAX_PDF, true],
        });
        if (!closed && revisionAtStart === revision) finishRead(download?.result, selected);
        return;
      }
      const [preview] = await chrome.scripting.executeScript({
        target: {tabId: browserTab},
        func: () => document.contentType === 'application/pdf' || !!document.querySelector('embed[type="application/pdf"]'),
      }).catch(() => []); // Chrome's built-in PDF viewer may not allow script injection.
      if (closed || revisionAtStart !== revision) return;
      if (preview?.result === false) {
        publish({status: 'manual'});
        return;
      }
      publish({status: 'reading'});
      const result = await fetchAct(tab.url.split('#', 1)[0], MAX_PDF, false);
      if (closed || revisionAtStart !== revision) return;
      finishRead(result, visible);
    } catch (error) {
      if (!closed && revisionAtStart === revision) publish({status: 'error', error: 'Chrome не смог прочитать ответ КАД. Проверьте открытую вкладку.'});
    } finally {
      running = false;
      if (!closed && revisionAtStart !== revision) void inspect();
    }
  }

  function finishRead(result, expected) {
    if (result?.status === 'ready' && sameAct(parseCourtUrl(result.url), expected)) {
      publish(result);
      stop();
    } else if (result?.status === 'manual' || result?.status === 'error') {
      publish(result);
    } else {
      publish({status: 'error', error: 'КАД не передал выбранный акт.'});
    }
  }

  function updated(tabId, change) {
    if (tabId !== browserTab) return;
    if (change.status === 'loading') {
      revision++;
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
      const origin = new URL(target.url).origin;
      let url = target.url;
      if (target.kind === 'pdf') {
        selected = target;
        if (origin === 'https://kad.arbitr.ru') url = `${origin}/Card/${target.caseId}`;
      }
      const tab = await chrome.tabs.create({url, active: true, openerTabId: port.sender.tab.id});
      if (closed) return;
      browserTab = tab.id;
      publish({status: 'opened'});
      void inspect();
    } else if (message?.type === 'retry' && browserTab && !running) {
      void inspect();
    } else if (message?.type === 'select' && browserTab && !selected && !running &&
        candidates.some(item => item.url === message.url)) {
      selected = parseCourtUrl(message.url);
      candidates = [];
      void inspect();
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
