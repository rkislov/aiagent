export const APP_ORIGIN = 'https://ai.kislovs.ru';
export const MAX_PDF = 12 * 1024 * 1024;
export const MAX_ACT_TEXT = 300_000;
const hosts = new Set(['kad.arbitr.ru', 'ras.arbitr.ru']);
const guid = '[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}';
const cardPath = new RegExp('^/Card/(' + guid + ')/?$', 'i');
const pdfPath = new RegExp('^/(?:Document/Pdf|Kad/PdfDocument)/(' + guid + ')/(' + guid + ')/([^/]+\\.pdf)$', 'i');

export function caseNumber(value) {
  return value?.match(/^[АA](\d{1,3}-\d{1,9}\/\d{2,4})$/i)?.[1];
}

export function parseCourtUrl(value) {
  if (typeof value !== 'string' || value.length > 1600 || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || url.port || !hosts.has(url.hostname)) return null;
    const path = decodeURIComponent(url.pathname);
    if (/[\x00-\x1f\\]/.test(path)) return null;
    const card = cardPath.exec(path);
    const pdf = pdfPath.exec(path);
    const number = url.hostname === 'kad.arbitr.ru' && /^\/Card\/?$/i.test(path) && caseNumber(url.searchParams.get('number'));
    if (number) {
      return {url: `https://kad.arbitr.ru/Card?number=${encodeURIComponent('A' + number)}`, number, kind: 'lookup'};
    }
    if (!card && !pdf) return null;
    url.hash = '';
    url.search = '';
    return {url: url.href, caseId: (card || pdf)[1].toLowerCase(), actId: pdf?.[2].toLowerCase(), name: pdf?.[3], kind: pdf ? 'pdf' : 'card'};
  } catch {
    return null;
  }
}

export function documentsInCase(anchors, {caseId, number, url}) {
  const links = new Map();
  const origin = new URL(url).origin;
  for (const anchor of anchors) {
    const item = parseCourtUrl(anchor.url);
    if (item?.kind !== 'pdf' || new URL(item.url).origin !== origin) continue;
    if (caseId ? item.caseId !== caseId : !item.name.toUpperCase().startsWith('A' + number.replace('/', '-') + '_')) continue;
    links.set(item.actId, {url: item.url, title: anchor.title.trim().slice(0, 140) || item.name});
  }
  return [...links.values()].slice(0, 20);
}

export function sameAct(left, right) {
  return left?.kind === 'pdf' && right?.kind === 'pdf' && left.caseId === right.caseId &&
    left.actId === right.actId && new URL(left.url).origin === new URL(right.url).origin;
}

export function selectedActText(info, tab, selected, tabId) {
  if (tab?.id !== tabId || !sameAct(parseCourtUrl(tab.url), selected) ||
      !sameAct(parseCourtUrl(info.pageUrl), selected)) return null;
  const text = info.selectionText?.trim();
  if (!text || text.length < 30 || text.length > MAX_ACT_TEXT) return null;
  return {status: 'text_ready', url: selected.url, text};
}

// Chrome serializes this function for execution in the case tab. Keep it self-contained.
export async function fetchAct(url, maxBytes, inCaseTab, request = fetch) {
  const response = await request(url, {
    credentials: 'include', redirect: inCaseTab ? 'follow' : 'manual',
    mode: inCaseTab ? 'same-origin' : 'cors', headers: {Accept: 'application/pdf'}, signal: AbortSignal.timeout(20000),
  });
  const html = (response.headers.get('Content-Type') || '').toLowerCase().startsWith('text/html');
  if ([401, 403, 429].includes(response.status) || response.type === 'opaqueredirect') {
    return {status: 'manual', error: response.status ? `КАД ответил HTTP ${response.status}.` : undefined};
  }
  if (html && response.ok) {
    return {status: 'manual'};
  }
  if (!response.ok) return {status: 'error', error: 'КАД ответил HTTP ' + response.status + '.'};
  const reader = response.body?.getReader();
  if (!reader) return {status: 'error', error: 'КАД не передал файл.'};
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBytes) return {status: 'error', error: `PDF превышает ${maxBytes / 1024 / 1024} МиБ.`};
      chunks.push(value);
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  if (new TextDecoder().decode(bytes.subarray(0, 5)) !== '%PDF-') {
    return {status: 'error', error: 'КАД не передал читаемый PDF.'};
  }
  // Chromium messages use JSON. Encode in chunks to avoid overflowing the call stack.
  let binary = '';
  for (let start = 0; start < bytes.length; start += 8192) {
    binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
  }
  return {status: 'ready', url: response.url || url, data: btoa(binary)};
}
