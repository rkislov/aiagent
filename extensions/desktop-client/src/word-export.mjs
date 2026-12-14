const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';

const xmlText = text => text.replace(/[^\u0009\u000A\u000D\u0020-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/gu, '')
  .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

export function exportWord(text, zipSync) {
  const encoder = new TextEncoder();
  const strToU8 = value => encoder.encode(value);
  const runs = line => line.split('\t').map(xmlText).map(value => '<w:t xml:space="preserve">' + value + '</w:t>').join('<w:tab/>');
  const body = text.split(/\r?\n/).map(line => '<w:p><w:pPr><w:jc w:val="both"/><w:ind w:firstLine="709"/></w:pPr><w:r>' +
    runs(line) + '</w:r></w:p>').join('');
  return zipSync({
    '[Content_Types].xml': strToU8('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
    '_rels/.rels': strToU8('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
    'word/document.xml': strToU8('<w:document xmlns:w="' + WORD_NS + '"><w:body>' + body +
      '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1417"/></w:sectPr></w:body></w:document>'),
  });
}
