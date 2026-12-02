import assert from 'node:assert/strict';
import test from 'node:test';
import {applyWordEdits, planWordEdits, readWordSnapshot} from '../../superagent/web/static/word-review.mjs';

const original = 'Срок поставки — пять дней.';
const edit = {old: 'пять дней', new: 'семь рабочих дней', comment: 'Уточнён срок.'};

function fakeOffice(text) {
  const writes = [];
  const document = {changeTrackingMode: 'Off', load() {}};
  const body = {
    text,
    load() {},
    getRange() { return this; },
    search(needle) {
      const range = {
        text: needle,
        load() {},
        insertText(value, location) {
          assert.equal(document.changeTrackingMode, 'TrackAll');
          writes.push([needle, value, location]);
          return {insertComment(comment) { writes.push(comment); }};
        },
      };
      return {items: text.includes(needle) ? [range] : [], load() { return this; }};
    },
  };
  document.body = body;
  document.getSelection = () => body;
  globalThis.Word = {run: action => action({document, sync: async () => {}})};
  return {body, document, writes};
}

test('applies the approved edit with tracking and restores the previous Word mode', async () => {
  const {document, writes} = fakeOffice(original);
  const snapshot = await readWordSnapshot('full');
  await applyWordEdits(snapshot, [edit]);
  assert.deepEqual(writes, [[edit.old, edit.new, 'Replace'], edit.comment]);
  assert.equal(document.changeTrackingMode, 'Off');
});

test('a document change aborts before starting any edits', async () => {
  const {body, document, writes} = fakeOffice(original);
  const snapshot = await readWordSnapshot('selection');
  body.text = 'Срок поставки — сорок дней.';
  await assert.rejects(applyWordEdits(snapshot, [edit]), /изменились после отправки/);
  assert.deepEqual(writes, []);
  assert.equal(document.changeTrackingMode, 'Off');
});

test('ambiguous and overlapping plan items are not applied directly', () => {
  assert.throws(() => planWordEdits({scope:'selection', text:original, body:original.repeat(2)}, [edit]), /одинаковые выделения/);
  assert.throws(() => planWordEdits({scope:'full', text:original, body:original},
    [edit, {old:' — пять', new:' — семь'}]), /пересекающиеся/);
});
