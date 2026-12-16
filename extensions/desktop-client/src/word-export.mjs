const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const PACKAGE_RELS = 'http://schemas.openxmlformats.org/package/2006/relationships';

const xmlText = text => text.replace(/[^\u0009\u000A\u000D\u0020-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/gu, '')
  .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');

const sourceNames = new Map([
  ['consultant.ru', 'КонсультантПлюс'], ['garant.ru', 'ГАРАНТ'], ['base.garant.ru', 'ГАРАНТ'],
  ['government.ru', 'Правительство России'], ['static.government.ru', 'Правительство России'],
  ['pravo.gov.ru', 'Правовая информация'], ['publication.pravo.gov.ru', 'Правовая информация'],
  ['kad.arbitr.ru', 'Картотека арбитражных дел'], ['vsrf.ru', 'Верховный Суд РФ'],
]);

function run(text, properties = '') {
  if (!text) return '';
  const content = text.split('\t').map(value => '<w:t xml:space="preserve">' + xmlText(value) + '</w:t>').join('<w:tab/>');
  return '<w:r>' + properties + content + '</w:r>';
}

// Private documents stay on the device. Only Word follows a URL, on a user's click.
const links = /`[^`]*`|\[([^\]]{1,256})\]\(((?:https?:\/\/|www\.)(?:[^\s()<>"«»]|\([^\s()<>"«»]*\))+)\)|(?<![\p{L}\p{N}._/@])(?:https?:\/\/|www\.)(?:[^\s()<>"«»]|\([^\s()<>"«»]*\))+/giu;

function inline(text, relationships, heading) {
  const normal = heading ? '<w:rPr><w:b/><w:sz w:val="26"/></w:rPr>' : '';
  let xml = '', offset = 0;
  for (const match of text.matchAll(links)) {
    const [full, label, address] = match;
    if (full.startsWith('`')) continue;
    const raw = address || full.replace(/[.,:;!?\]]+$/, '');
    const target = /^www\./i.test(raw) ? 'https://' + raw : raw;
    let url;
    try { url = new URL(target); } catch { continue; }
    if (url.username || url.password || /[\x00-\x1f\\]/.test(target)) continue;
    const host = url.hostname.replace(/^www\./, '');
    const name = sourceNames.get(host) || (/(^|\.)sudrf\.ru$/.test(host) ? 'ГАС «Правосудие»' : host);
    const short = name + (/\.pdf$/i.test(url.pathname) ? ' (PDF)' : '');
    const title = label && label !== raw ? label : (raw.length > 40 || url.search ? short : raw);
    if (!relationships.has(target)) relationships.set(target, 'rId' + (relationships.size + 1));
    xml += run(text.slice(offset, match.index), normal) +
      '<w:hyperlink r:id="' + relationships.get(target) + '" w:tooltip="' + xmlText(target) + '">' +
      run(title, '<w:rPr><w:color w:val="214F76"/><w:u w:val="single"/></w:rPr>') + '</w:hyperlink>';
    offset = match.index + (address ? full.length : raw.length);
  }
  return xml + run(text.slice(offset), normal);
}

export function exportWord(text, zipSync) {
  const encoder = new TextEncoder();
  const strToU8 = value => encoder.encode(value);
  const relationships = new Map();
  let fenced = false;
  const body = text.replace(/[\r\n]+$/, '').split(/\r?\n/).map(line => {
    const marker = /^\s*```/.test(line);
    const code = fenced || marker;
    if (marker) fenced = !fenced;
    const heading = !code && /^(?:(#{1,6})\s+(.+)|\*\*(.+)\*\*)$/.exec(line);
    const value = heading ? heading[2] || heading[3] : line;
    const blank = !line.trim();
    const keep = !code && (heading || blank || (line.length < 120 && line.trimEnd().endsWith(':')));
    const intro = heading || code || /^\s*(?:[-*•]|\d+[.)])\s/.test(line);
    const props = (keep ? '<w:keepNext/>' : '') + (line.length < 220 ? '<w:keepLines/>' : '') +
      '<w:widowControl/>' + (blank ? '<w:spacing w:line="80" w:lineRule="exact"/>' : '<w:spacing w:after="60"/>') +
      (intro ? '<w:jc w:val="left"/>' : '<w:ind w:firstLine="709"/><w:jc w:val="both"/>') +
      (heading ? '<w:outlineLvl w:val="' + ((heading[1]?.length || 1) - 1) + '"/>' : '');
    const content = code ? run(line) : inline(value, relationships, heading);
    return '<w:p><w:pPr>' + props + '</w:pPr>' + content + '</w:p>';
  }).join('');
  const parts = {
    '[Content_Types].xml': strToU8('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
    '_rels/.rels': strToU8('<Relationships xmlns="' + PACKAGE_RELS + '">' +
      '<Relationship Id="rId1" Type="' + REL_NS + '/officeDocument" Target="word/document.xml"/></Relationships>'),
    'word/document.xml': strToU8('<w:document xmlns:w="' + WORD_NS + '" xmlns:r="' + REL_NS + '"><w:body>' + body +
      '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1417"/></w:sectPr></w:body></w:document>'),
  };
  if (relationships.size) {
    parts['word/_rels/document.xml.rels'] = strToU8('<Relationships xmlns="' + PACKAGE_RELS + '">' +
      Array.from(relationships, ([target, id]) => '<Relationship Id="' + id + '" Type="' + REL_NS +
        '/hyperlink" Target="' + xmlText(target) + '" TargetMode="External"/>').join('') + '</Relationships>');
  }
  return zipSync(parts);
}
