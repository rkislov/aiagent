import {APP_ORIGIN, MAX_ACT_TEXT, MAX_PDF, documentsInCase, fetchAct, parseCourtUrl, sameAct, selectedActText} from './court.mjs';

const selectionCommand = 'aiagent-kad-act-selection';
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => chrome.contextMenus.create({
    id: selectionCommand, title: 'Передать текст акта в aiagent', contexts: ['selection'],
    documentUrlPatterns: ['https://kad.arbitr.ru/*', 'https://ras.arbitr.ru/*'],
  }));
});

chrome.runtime.onConnectExternal.addListener(port => {
  if (port.name !== 'aiagent-kad-v1' || port.sender?.origin !== APP_ORIGIN || !port.sender.tab?.id) {
    port.disconnect();
    return;
  }
  let target, browserTab, selected, running, readingTab = false, closed = false, revision = 0;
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
    chrome.contextMenus.onClicked.removeListener(copySelection);
  }

  function copySelection(info, tab) {
    if (closed || !readingTab || info.menuItemId !== selectionCommand || tab?.id !== browserTab) return;
    const result = selectedActText(info, tab, selected, browserTab);
    if (!result) {
      publish({status: 'select_text', url: selected.url, error: 'Выделите текст нужного акта. Лимит передачи — 300 000 знаков.'});
      return;
    }
    publish(result);
    stop();
    void chrome.tabs.update(port.sender.tab.id, {active: true}).catch(() => {});
  }

  async function inspect() {
    if (closed || !browserTab || running) return;
    const revisionAtStart = revision;
    running = true;
    try {
      const tab = await chrome.tabs.get(browserTab);
      if (closed || revisionAtStart !== revision || tab.status !== 'complete') return;
      const visible = parseCourtUrl(tab.url);
      const matches = visible?.kind === 'pdf' ? sameAct(visible, selected ?? target) : target.kind === 'lookup'
        ? visible?.kind === 'card' || visible?.number === target.number : visible?.caseId === target.caseId;
      if (!visible || !matches || new URL(visible.url).origin !== new URL(target.url).origin) {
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
        }).catch(() => []);
        if (!closed && revisionAtStart === revision && !finishPdf(download?.result, selected)) {
          readingTab = true;
          publish({status: 'opening_act'});
          await chrome.tabs.update(browserTab, {url: selected.url, active: true});
        }
        return;
      }
      if (!readingTab) {
        publish({status: 'reading'});
        const result = await fetchAct(tab.url.split('#', 1)[0], MAX_PDF, false).catch(() => null);
        if (closed || revisionAtStart !== revision || finishPdf(result, visible)) return;
      }
      readingTab = true;
      const [view] = await chrome.scripting.executeScript({
        target: {tabId: browserTab},
        args: [visible.name, MAX_ACT_TEXT],
        func: (name, limit) => {
          if (document.contentType === 'application/pdf' || document.querySelector('embed[type="application/pdf"]')) return {};
          const number = name.match(/^[АA](\d{1,3}-\d{1,9})-(\d{2,4})_/i);
          const text = document.querySelector('article, main, [role="main"]')?.innerText.trim();
          if (document.querySelector('iframe[src*="captcha"], input[type="password"], [id*="captcha"]')) return {manual: true};
          if (number && text?.length <= limit && text.includes(`${number[1]}/${number[2]}`) &&
              /(?:^|\n)\s*(?:ОПРЕДЕЛИЛ|РЕШИЛ|ПОСТАНОВИЛ)\s*:/im.test(text)) return {text};
          return {};
        },
      }).catch(() => []); // Chrome's built-in PDF viewer may not allow script injection.
      if (closed || revisionAtStart !== revision) return;
      if (view?.result?.manual) {
        publish({status: 'manual'});
      } else if (view?.result?.text) {
        publish({status: 'text_ready', url: visible.url, text: view.result.text});
        stop();
      } else {
        publish({status: 'select_text', url: visible.url});
      }
    } catch (error) {
      if (!closed && revisionAtStart === revision) publish({status: 'error', error: 'Chrome не смог прочитать ответ КАД. Проверьте открытую вкладку.'});
    } finally {
      running = false;
      if (!closed && revisionAtStart !== revision) void inspect();
    }
  }

  function finishPdf(result, expected) {
    if (result?.status !== 'ready' || !sameAct(parseCourtUrl(result.url), expected)) return false;
    publish(result);
    stop();
    return true;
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
    } else if (message?.type === 'focus' && browserTab) {
      await chrome.tabs.update(browserTab, {active: true});
    } else if (message?.type === 'select' && browserTab && !selected && !running &&
        candidates.some(item => item.url === message.url)) {
      selected = parseCourtUrl(message.url);
      candidates = [];
      void inspect();
    }
  }

  chrome.tabs.onUpdated.addListener(updated);
  chrome.tabs.onRemoved.addListener(removed);
  chrome.contextMenus.onClicked.addListener(copySelection);
  port.onDisconnect.addListener(stop);
  port.onMessage.addListener(message => {void handle(message).catch(() => {
    publish({status: 'error', error: 'Не удалось открыть выбранный акт в Chrome.'});
    stop();
  });});
  publish({status: 'connected'});
});
