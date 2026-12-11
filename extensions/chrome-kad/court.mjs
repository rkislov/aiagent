export const APP_ORIGIN = 'https://ai.kislovs.ru';
export const MAX_PDF = 12 * 1024 * 1024;
const hosts = new Set(['kad.arbitr.ru', 'ras.arbitr.ru']);
const guid = '[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}';
const cardPath = new RegExp('^/Card/(' + guid + ')/?$', 'i');
const pdfPath = new RegExp('^/(?:Document/Pdf|Kad/PdfDocument)/(' + guid + ')/' + guid + '/([^/]+\\.pdf)$', 'i');

export function parseCourtUrl(value) {
  if (typeof value !== 'string' || value.length > 1600 || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || url.port || !hosts.has(url.hostname)) return null;
    const path = decodeURIComponent(url.pathname);
    if (/[\x00-\x1f\\]/.test(path)) return null;
    const card = cardPath.exec(path);
    const pdf = pdfPath.exec(path);
    if (!card && !pdf) return null;
    url.hash = '';
    url.search = '';
    return {url: url.href, caseId: (card || pdf)[1].toLowerCase(), name: pdf?.[2], kind: pdf ? 'pdf' : 'card'};
  } catch {
    return null;
  }
}

export function documentsInCase(anchors, caseId) {
  const links = new Map();
  for (const anchor of anchors) {
    const item = parseCourtUrl(anchor.url);
    if (item?.kind === 'pdf' && item.caseId === caseId) {
      links.set(item.url, {url: item.url, title: anchor.title.trim().slice(0, 140) || item.name});
    }
  }
  return [...links.values()].slice(0, 20);
}

export async function fetchAct(document, signal, request = fetch) {
  const response = await request(document.url, {credentials: 'include', redirect: 'manual', signal});
  if (response.status === 401 || response.status === 403 || response.type === 'opaqueredirect' ||
      (response.headers.get('Content-Type') || '').toLowerCase().startsWith('text/html')) {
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
      if (size > MAX_PDF) return {status: 'error', error: 'PDF превышает 12 МиБ.'};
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
  return {status: 'ready', url: document.url, data: btoa(binary)};
}
