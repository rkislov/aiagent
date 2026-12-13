import {parseCourtUrl} from '../../extensions/chrome-kad/court.mjs';

export function legalChatRequest(text) {
  if (/(?:^|[^\p{L}])(?:в|через|из)\s+(?:систем[еуые]\s+)?[«"]?гарант(?:е|а)?(?!\p{L})/iu.test(text) ||
      /https:\/\/(?:internet|d)\.garant\.ru\//i.test(text)) return null;
  if (!/подбер|подобр|найд|найти|откро|откры|прочт|прочита|свер|посмотр|проверь|проверить|разбер|проанализир|собер|выгруз|word|docx/i.test(text)) return null;
  const courtLink = [...text.matchAll(/https:\/\/[^\s"<>\])]+/g)]
    .map(match => parseCourtUrl(match[0].replace(/[,.!?;:]+$/, ''))).find(Boolean);
  const number = text.match(/(?<![\p{L}\d])[АA](\d{1,3}[-‑–]\d{1,9}\/\d{2,4})(?!\d)/iu)?.[1].replace(/[-‑–]/, '-');
  const query = text.trim().slice(0, 350);
  if (courtLink || (number && /кад|арбитраж|судебн|решени|акт|определени|постановлен/i.test(text))) {
    const date = text.match(/\b(\d{2})\.(\d{2})\.(20\d{2})\b/);
    const quote = text.match(/(?:цитат[уыа]|фраз[уыа])\s*[:–-]?\s*[«"]([^»"\n]{3,500})[»"]/i)?.[1];
    const url = courtLink?.url || `https://kad.arbitr.ru/Card?number=${encodeURIComponent('A' + number)}`;
    return {text, query, url, quote, actDate: date ? `${date[3]}${date[2]}${date[1]}` : undefined};
  }
  if (/судебн[а-яё]+\s+практик[а-яё]*/i.test(text)) return {query};
  return null;
}
