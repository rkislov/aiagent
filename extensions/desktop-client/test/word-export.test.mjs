import assert from 'node:assert/strict';
import test from 'node:test';
import {unzipSync, zipSync, strFromU8} from 'fflate';
import {exportWord} from '../src/word-export.mjs';

function parts(text) {
  const files = unzipSync(exportWord(text, zipSync));
  const xml = strFromU8(files['word/document.xml']);
  const rels = files['word/_rels/document.xml.rels'];
  return {xml, relationships: rels && strFromU8(rels)};
}

test('Word keeps headings and introductions with their text, protects short paragraphs and long paragraph endings', () => {
  const {xml} = parts('## Раздел\n\nРабота:\n- Опыт\n' + 'Текст '.repeat(60) + '\n');
  const sections = xml.split('<w:p>').slice(1);
  assert.equal(sections.length, 5);
  assert(sections.every(p => p.includes('<w:widowControl/>')));
  assert(sections.slice(0, 3).every(p => p.includes('<w:keepNext/>')));
  assert.match(sections[0], /<w:outlineLvl w:val="1"\/>/);
  assert.match(sections[0], />Раздел<\/w:t>/);
  assert.match(sections[3], /<w:keepLines\/>/);
  assert.doesNotMatch(sections[4], /keepLines|keepNext/);
});

test('local exports use readable labels and exact external targets, including punctuation, parentheses and query strings', () => {
  const raw = 'https://static.government.ru/files/act(2026).pdf?utm=x&v=2';
  const {xml, relationships} = parts('Источники (' + raw + '), [Акт & дата](' + raw + ').');
  assert.match(xml, />Правительство России \(PDF\)<\/w:t>/);
  assert.match(xml, />\), <\/w:t>/);
  assert.match(xml, />Акт &amp; дата<\/w:t>/);
  assert.equal(xml.match(/r:id="rId1"/g).length, 2);
  assert.equal(relationships.match(/TargetMode="External"/g).length, 1);
  assert(relationships.includes('Target="' + raw.replace('&', '&amp;') + '"'));
});

test('a private export leaves code, non-web links and credentials as ordinary text', () => {
  const {xml, relationships} = parts('https://name:secret@example.net/\n[file](file:///a)\n`https://test.invalid`\n```\nhttps://test.invalid\n```');
  assert.equal(relationships, undefined);
  assert.doesNotMatch(xml, /<w:hyperlink/);
});
