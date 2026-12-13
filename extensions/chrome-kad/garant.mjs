export const garantOrigins = ['https://internet.garant.ru', 'https://d.garant.ru'];
export const garantPermission = {origins: garantOrigins.map(origin => origin + '/*')};
const loginOrigin = 'https://account.garant.ru';

// Runs against the rendered search and document views in the authorised tab.
export function readGarantPage(request, origins, submitSearch) {
  if (!origins.includes(location.origin)) return {status: 'login'};
  if (document.querySelector('input[type="password"], input[autocomplete="username"], iframe[src*="captcha"]')) {
    return {status: 'login'};
  }
  const normal = value => String(value || '').normalize('NFC').replace(/\s+/gu, ' ').trim().toLowerCase().replace(/ё/g, 'е');
  const visible = element => element?.getClientRects().length > 0;
  const decode = hash => {
    try {return decodeURIComponent(hash.replace(/^#/, ''));}
    catch {return '';}
  };
  const route = decode(location.hash);
  const link = (href, anchor = '') => {
    const url = new URL(href, location.href);
    if (!origins.includes(url.origin) || url.pathname !== '/') return null;
    const match = decode(url.hash).match(/^\/document\/([1-9]\d{0,15})(\/(?:paragraph|entry)\/\d{1,16})?(?=\/|:|$)/);
    return match && {topic: Number(match[1]), url: url.origin + '/#/document/' + match[1] + (anchor || match[2] || '')};
  };
  const readDocument = (target, query) => {
    const pages = Array.from(document.querySelectorAll('.page[data-page][status="loaded"]')).filter(visible);
    const textRoot = pages[0]?.parentElement;
    if (!textRoot) return null;
    const documentBox = textRoot.closest('[id^="documentInfinityViewer-"], [role="main"], article') || textRoot;
    const title = documentBox.querySelector('p[id^="p_"], h1')?.innerText.trim() || document.title.trim();
    const revision = document.body.innerText.match(/(?:^|\n)((?:Актуальная|Текущая|Предыдущая|Будущая) ред(?:\.|акция)[^\n]{1,190})/i)?.[1] || '';
    if (!title) return null;
    if (!query) return {url: target.url, title: title.slice(0, 1000), revision,
      text: request.action === 'info' ? pages[0].innerText.trim().slice(0, 8000) : ''};

    const paragraphs = pages.flatMap(page => Array.from(page.querySelectorAll('p[id^="p_"], h1, h2, h3, h4')).filter(visible));
    const exact = normal(query);
    const article = exact.match(/^(?:ст(?:атья|\.)?\s*)?(\d+(?:\.\d+)?)\.?$/)?.[1];
    const articleTitle = paragraph => normal(paragraph.innerText).match(/^статья\s+(\d+(?:\.\d+)*)(?=[\s.]|$)/)?.[1];
    const paragraph = paragraphs.find(element => article ? articleTitle(element) === article : normal(element.innerText).includes(exact));
    if (!paragraph) {
      if (article) {
        const indexLink = Array.from(document.querySelectorAll('a[href*="document"]')).filter(visible).find(anchor => articleTitle(anchor) === article);
        const targetLink = indexLink && link(indexLink.href);
        if (targetLink?.topic === target.topic && targetLink.url !== target.url) return {jump: targetLink.url};
      }
      return null;
    }
    const block = paragraph.closest('[data-relativeblockid]');
    const position = paragraphs.indexOf(paragraph);
    const nextHeading = article ? paragraphs.findIndex((element, index) => index > position && articleTitle(element)) : -1;
    const content = block?.innerText.trim() || paragraphs.slice(position, nextHeading > 0 ? nextHeading : position + 5)
      .map(element => element.innerText.trim()).join('\n');
    const paragraphId = paragraph.id.match(/^p_(\d{1,16})$/)?.[1];
    const source = link(location.href, paragraphId ? '/paragraph/' + paragraphId : '') || target;
    return {url: source.url, title: title.slice(0, 1000), revision, text: content.slice(0, 14000)};
  };

  const documentLink = link(location.href);
  if (request.action !== 'search') {
    if (documentLink?.topic !== request.topic) return {status: 'document'};
    const result = readDocument(documentLink, request.query);
    if (result?.jump) return {status: 'jump', url: result.jump};
    return result ? {status: 'ready', result: {kind: 'document', documents: [result]}} : {status: 'fragment'};
  }

  if (normal(route).startsWith('/basesearch/' + normal(request.query) + '/')) {
    const results = new Map();
    for (const anchor of document.querySelectorAll('ul.list li > a[href*="document"]')) {
      if (!visible(anchor)) continue;
      const source = link(anchor.href);
      const title = anchor.querySelector('.name')?.innerText.trim();
      if (!source || !title || results.has(source.topic)) continue;
      results.set(source.topic, {title: title.slice(0, 1000), url: source.url});
      if (results.size >= request.limit) break;
    }
    if (results.size || /(?:^|\n)(?:документы не найдены|ничего не найдено)(?:[.!\s]|$)/i.test(document.body.innerText)) {
      return {status: 'ready', result: {kind: 'results', documents: Array.from(results.values())}};
    }
  }
  if (!submitSearch && documentLink) {
    const result = readDocument(documentLink);
    if (result) return {status: 'ready', result: {kind: 'results', documents: [result]}};
  }
  if (submitSearch) {
    const field = Array.from(document.querySelectorAll('input[role="textbox"][maxlength="301"]')).find(visible);
    const submit = Array.from(document.querySelectorAll('a.makeSearch, button.makeSearch')).find(visible);
    if (field && submit && !field.disabled && !submit.classList.contains('x-btn-disabled')) {
      field.focus();
      field.value = request.query;
      field.dispatchEvent(new Event('input', {bubbles: true}));
      field.dispatchEvent(new KeyboardEvent('keyup', {key: request.query.at(-1), bubbles: true}));
      submit.click();
      return {status: 'searching', submitted: true};
    }
  }
  return {status: 'searching'};
}

function requestFrom(message) {
  const query = message?.request?.query;
  const {action, topic, limit} = message?.request || {};
  const validQuery = typeof query === 'string' && query.trim() && query.length <= 300;
  if (action === 'search' && validQuery && Number.isInteger(limit) && limit >= 1 && limit <= 10) {
    return {action, query, limit};
  }
  if (Number.isSafeInteger(topic) && topic > 0 && (action === 'info' || (action === 'excerpt' && validQuery))) {
    return action === 'info' ? {action, topic} : {action, topic, query};
  }
  return null;
}

export function connectGarant(port) {
  let closed = false, started = false, browserTab, submitted = false, jumped = false;
  let lastStatus, manualCheck = false;
  port.onDisconnect.addListener(() => {closed = true;});
  function publish(message) {
    if (closed) return;
    try {port.postMessage(message);}
    catch {closed = true;}
  }
  function status(value) {
    if (lastStatus === value) return;
    lastStatus = value;
    publish({status: value});
  }
  async function search(request) {
    const target = garantOrigins[0] + (request.topic ? '/#/document/' + request.topic + '/paragraph/1' : '/');
    browserTab = (await chrome.tabs.create({url: target, active: true, openerTabId: port.sender.tab.id})).id;
    const deadline = Date.now() + 235000;
    let activeSince = Date.now();
    let sawLogin = false, restoredDocument = false;
    while (!closed && Date.now() < deadline) {
      const tab = await chrome.tabs.get(browserTab);
      const origin = tab.url && new URL(tab.url).origin;
      if (origin === loginOrigin) {
        sawLogin = true;
        status('login');
        activeSince = Date.now();
      } else if (garantOrigins.includes(origin) && tab.status === 'complete') {
        const [view] = await chrome.scripting.executeScript({
          target: {tabId: browserTab}, func: readGarantPage, args: [request, garantOrigins, !submitted && !manualCheck],
        }).catch(() => []);
        if (closed) return;
        const page = view?.result;
        if (page?.submitted) {
          submitted = true;
          activeSince = Date.now();
        }
        const latest = await chrome.tabs.get(browserTab);
        if (tab.url !== latest.url) continue;
        if (page?.status === 'ready') {
          publish(page);
          await chrome.tabs.update(port.sender.tab.id, {active: true}).catch(() => {});
          return;
        }
        if (page?.status === 'jump' && !jumped) {
          jumped = true;
          await chrome.tabs.update(browserTab, {url: page.url});
        } else if (page?.status === 'document' && sawLogin && !restoredDocument && request.topic) {
          restoredDocument = true;
          await chrome.tabs.update(browserTab, {url: target});
        } else if (page?.status === 'login') {
          sawLogin = true;
          status('login');
          activeSince = Date.now();
        } else if (Date.now() - activeSince > 18000) {
          status(request.action === 'search' ? 'search_manual' : 'fragment');
        } else {
          status('reading');
        }
      } else if (origin && !garantOrigins.includes(origin) && tab.status === 'complete') {
        status('site');
      }
      await new Promise(resolve => setTimeout(resolve, 750));
    }
    publish({status: 'expired'});
  }

  port.onMessage.addListener(message => {
    async function handle() {
      if (closed) return;
      if (message?.type === 'setup') {
        await chrome.runtime.openOptionsPage();
      } else if (message?.type === 'focus' && browserTab) {
        await chrome.tabs.update(browserTab, {active: true});
      } else if (message?.type === 'read' && browserTab) {
        manualCheck = true;
      } else if (message?.type === 'open' && !started) {
        if (!await chrome.permissions.contains(garantPermission)) {
          status('permission');
          return;
        }
        started = true;
        const request = requestFrom(message);
        if (!request) {status('error'); return;}
        status('opening');
        await search(request);
      }
    }
    void handle().catch(() => status('error'));
  });
  status('connected');
}
