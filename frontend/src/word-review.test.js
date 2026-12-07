import assert from 'node:assert/strict';
import test from 'node:test';
import {applyWordEdits, planWordEdits, readWordSnapshot} from '../../superagent/web/static/word-review.mjs';

const original = 'Срок поставки — пять дней.';
const edit = {old: 'пять дней', new: 'семь рабочих дней', comment: 'Уточнён срок.'};

function fakeOffice(text, find = null) {
  const writes = [];
  const document = {changeTrackingMode: 'Off', load() {}};
  const body = {
    text,
    load() {},
    getRange() { return this; },
    search(needle) {
      if (find) return find(needle);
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

test('uses complete Word ranges for long paragraphs and multiline cells', async () => {
  const clause = 'Общий раздел. '.repeat(24) + '\vНаниматель подписывает акт.';
  const cellLines = ['Подпись', 'ФИО: __________', 'Подпись: __________'];
  const {body, document, writes} = fakeOffice('Вступление\r' + clause + '\r' + cellLines.join('\r') + '\x07',
    () => assert.fail('A complete paragraph or cell does not need Word Find'));
  function range(value) {
    return {
      text: value,
      load() { return this; },
      expandTo(last) { assert.equal(last.text, cellLines.at(-1)); return range(cellLines.join('\r')); },
      insertText(replacement, location) {
        assert.equal(document.changeTrackingMode, 'TrackAll');
        writes.push([value, replacement, location]);
        return {insertComment(comment) { writes.push(comment); }};
      },
    };
  }
  function paragraph(value, tableNestingLevel) {
    return {tableNestingLevel, getRange(location) { assert.equal(location, 'Content'); return range(value); }};
  }
  const cellParagraphs = cellLines.map(text => paragraph(text, 1));
  const collection = items => ({items, load() { return this; }});
  body.paragraphs = collection([
    paragraph('Вступление', 0), paragraph(clause, 0), ...cellParagraphs,
  ]);
  body.tables = collection([
    {nestingLevel: 2},
    {nestingLevel: 1, getCellOrNullObject(row, column) {
      assert.deepEqual([row, column], [0, 0]);
      return {isNullObject: false, body: {paragraphs: collection(cellParagraphs)}, load() { return this; }};
    }},
  ]);
  const snapshot = await readWordSnapshot('full');
  await applyWordEdits(snapshot, [
    {path:'paragraph/2', old:clause.replace('\v', '\n'), new:'Общий раздел.\nСтороны подписывают акт.'},
    {path:'table/1/1/1', old:cellLines.join('\n'), new:'Реквизиты\nФИО: __________\nДата: __________\nПодпись: __________'},
  ]);
  assert.deepEqual(writes, [
    [cellLines.join('\r'), 'Реквизиты\nФИО: __________\nДата: __________\nПодпись: __________', 'Replace'],
    [clause, 'Общий раздел.\nСтороны подписывают акт.', 'Replace'],
  ]);
});

test('anchors a multiline partial selection without using paragraph search codes', async () => {
  const old = 'Первая строка\nВторая строка';
  const full = 'Вступление. ' + old + '. Конец.';
  const searched = [];
  const {document, writes} = fakeOffice(full, needle => {
    searched.push(needle);
    return {
      load() { return this; },
      items: [{
        expandTo() {
          return {
            text: old.replace('\n', '\r'),
            load() {},
            insertText(value) {
              assert.equal(document.changeTrackingMode, 'TrackAll');
              writes.push(value);
            },
          };
        },
      }],
    };
  });
  const snapshot = await readWordSnapshot('selection');
  await applyWordEdits(snapshot, [{old, new:'Новый текст'}]);
  assert.deepEqual(searched, ['Первая строка', 'Вторая строка']);
  assert.deepEqual(writes, ['Новый текст']);
});

test('applies the approved edit with tracking and restores the previous Word mode', async () => {
  const {document, writes} = fakeOffice(original);
  const snapshot = await readWordSnapshot('full');
  await applyWordEdits(snapshot, [edit]);
  assert.deepEqual(writes, [[edit.old, edit.new, 'Replace'], edit.comment]);
  assert.equal(document.changeTrackingMode, 'Off');
});

test('applies only the approved ending at the specified paragraph', async () => {
  const clause = '😀 Сторона согласовала условия договора.';
  const full = clause + '\n' + clause;
  const {body, document, writes} = fakeOffice(full);
  function range(start, end) {
    return {
      start, end, text: full.slice(start, end),
      load() { return this; },
      getRange(where) { return where === 'Start' ? range(start, start) : range(end, end); },
      expandTo(other) { return range(Math.min(start, other.start), Math.max(end, other.end)); },
      search(needle) {
        const items = [];
        for (let match = full.indexOf(needle, start); match >= 0 && match + needle.length <= end;
          match = full.indexOf(needle, match + needle.length)) {
          items.push(range(match, match + needle.length));
        }
        return {items, load() { return this; }};
      },
      insertText(value, location) {
        assert.equal(document.changeTrackingMode, 'TrackAll');
        writes.push([this.text, value, location, start]);
        return {insertComment(comment) { writes.push(comment); }};
      },
    };
  }
  body.getRange = () => range(0, full.length);
  body.paragraphs = {
    items: [0, clause.length + 1].map(start => ({
      tableNestingLevel: 0,
      getRange: () => range(start, start + clause.length),
    })),
    load() { return this; },
  };
  const position = clause.lastIndexOf('а');
  const offset = [...clause.slice(0, position)].length;
  const snapshot = await readWordSnapshot('full');
  await applyWordEdits(snapshot, [{
    path: 'paragraph/2', old: clause, new: clause.replace('договора', 'договоров'), comment: 'Уточнено число.',
  }, {
    path: 'paragraph/2', old: clause, new: clause,
  }], [[[offset, offset + 1, 'ов']], []]);
  assert.deepEqual(writes, [['а', 'ов', 'Replace', clause.length + 1 + position], 'Уточнено число.']);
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

test('matches a corrected paragraph deletion against the actual Word text', () => {
  const text = 'Порядок поставки предусмотрен пунктом 104.';
  const snapshot = {scope: 'full', text, body: text};
  const edits = [{path: 'paragraph/1', old: text.replace('поставки', 'поствки'), new: ''}];
  const [edit] = planWordEdits(snapshot, edits, [[[0, text.length, '']]], {'0': text});
  assert.equal(edit.old, text);
  assert.deepEqual(edit.changes, [[0, text.length, '']]);
});
