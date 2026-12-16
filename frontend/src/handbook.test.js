import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, mkdtempSync, rmSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const staticDir = new URL('../../superagent/web/static/', import.meta.url);
const asset = name => readFileSync(new URL(name, staticDir), 'utf8');
const book = asset('guide.html');

test('handbook links point to unique, existing sections and current assets', () => {
  const anchors = [...book.matchAll(/ id="([^"]+)"/g)].map(m => m[1]);
  const ids = new Set(anchors);
  assert.equal(ids.size, anchors.length);
  for (const [, id] of book.matchAll(/ href="#([^"]+)"/g)) assert.ok(ids.has(id), id);
  for (const name of ['guide.js','guide.css']) {
    const digest = createHash('sha256').update(asset(name)).digest('hex').slice(0,12);
    assert.ok(book.includes(name + '?v=' + digest));
  }
  assert.ok(!/<script[^>]*>[^<]+/.test(book), 'online script must remain external');
});

test('standalone edition embeds scripts, styles and images, and has the same chapters', () => {
  const dir = mkdtempSync(join(tmpdir(), 'handbook-test-'));
  try {
    const out = join(dir,'guide.html');
    execFileSync(process.execPath, [fileURLToPath(new URL('../build-guide.mjs',import.meta.url)), '--offline', out]);
    const html = readFileSync(out, 'utf8');
    assert.ok(html.includes('<style>') && html.includes('<script>'));
    assert.ok(!/<(?:img|script)\b[^>]* src="(?!data:)|<link\b[^>]* rel="stylesheet"/.test(html));
    const chapters = text => text.slice(text.indexOf('<div id="chapters">'),text.indexOf('</main>'));
    const hash = text => createHash('sha256').update(chapters(text)).digest('hex');
    assert.ok(chapters(html).includes('data-chapter="chat"'));
    assert.equal(hash(html),hash(book));
  } finally {
    rmSync(dir,{recursive:true,force:true});
  }
});
