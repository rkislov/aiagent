function normalize(text) {
  return text.replace(/\r\n|\r|\v/g, '\n').replace(/\x07/g, '');
}

function scopeRange(document, scope) {
  return scope === 'selection' ? document.getSelection() : document.body.getRange();
}

export async function readWordSnapshot(scope) {
  return Word.run(async context => {
    const body = context.document.body;
    body.load('text');
    const range = scopeRange(context.document, scope);
    range.load('text');
    await context.sync();
    return {scope, text: normalize(range.text), body: normalize(body.text)};
  });
}

export function planWordEdits(snapshot, edits) {
  if (snapshot.scope === 'selection' && !uniqueText(snapshot.body, snapshot.text)) {
    throw new Error('В документе есть одинаковые выделения. Откройте копию с правками.');
  }
  const plan = edits.map(edit => {
    const old = normalize(edit.old);
    const start = snapshot.text.indexOf(old);
    if (!uniqueText(snapshot.text, old)) {
      throw new Error('Word не может однозначно определить место одной из правок. Откройте копию с правками.');
    }
    return {...edit, old, start, end: start + old.length};
  }).sort((a, b) => b.start - a.start);
  if (plan.some((edit, index) => index > 0 && edit.end > plan[index - 1].start)) {
    throw new Error('В правках есть пересекающиеся фрагменты. Откройте копию с правками.');
  }
  return plan;
}

function uniqueText(text, piece) {
  return !!piece && text.indexOf(piece) !== -1 && text.indexOf(piece) === text.lastIndexOf(piece);
}

function searchLiteral(text) {
  return text.replaceAll('^', '^^').replaceAll('\t', '^t').replaceAll('\n', '^l');
}

function matchingRange(scope, edit) {
  const search = text => scope.search(searchLiteral(text), {matchCase: true}).load('items/text');
  const lines = edit.old.split('\n');
  if (lines.length === 1 && searchLiteral(edit.old).length <= 240) {
    const matches = search(edit.old);
    return () => {
      if (matches.items.length !== 1) return null;
      return matches.items[0];
    };
  }
  // Keep the search anchors inside lines. Word uses different codes for manual
  // line breaks and paragraph marks.
  const start = lines[0].slice(0, 110);
  const end = lines.at(-1).slice(-110);
  if (!start || !end) return () => null;
  const first = search(start);
  const last = search(end);
  return () => {
    if (first.items.length !== 1 || last.items.length !== 1) return null;
    return first.items[0].expandTo(last.items[0]);
  };
}

async function documentRanges(context, body, plan) {
  const paths = plan.map(edit => edit.path?.split('/') || []);
  const paragraphs = paths.some(([kind]) => kind === 'paragraph')
    ? body.paragraphs.load('items/tableNestingLevel') : null;
  const tables = paths.some(([kind]) => kind === 'table')
    ? body.tables.load('items/nestingLevel') : null;
  if (!paragraphs && !tables) return plan.map(() => null);
  await context.sync();
  const bodyParagraphs = paragraphs?.items.filter(paragraph => paragraph.tableNestingLevel === 0);
  const topTables = tables?.items.filter(table => table.nestingLevel === 1);
  const cells = paths.map(([kind, table, row, column]) => kind === 'table'
    ? topTables?.[Number(table) - 1]?.getCellOrNullObject(Number(row) - 1, Number(column) - 1).load('rowIndex')
    : null);
  if (cells.some(Boolean)) await context.sync();
  const cellParagraphs = cells.map(cell => cell && !cell.isNullObject
    ? cell.body.paragraphs.load('items/tableNestingLevel') : null);
  if (cellParagraphs.some(Boolean)) await context.sync();
  const ranges = paths.map(([kind, index], position) => {
    if (kind === 'paragraph') return bodyParagraphs?.[Number(index) - 1]?.getRange('Content') ?? null;
    const items = cellParagraphs[position]?.items;
    if (!items?.length || items.some(paragraph => paragraph.tableNestingLevel !== 1)) return null;
    // Exclude the final paragraph and cell marks so replacing text cannot
    // consume a table boundary.
    const first = items[0].getRange('Content');
    return items.length === 1 ? first : first.expandTo(items.at(-1).getRange('Content'));
  });
  for (const range of ranges) range?.load('text');
  await context.sync();
  return ranges;
}

export async function applyWordEdits(snapshot, edits) {
  const plan = planWordEdits(snapshot, edits);
  return Word.run(async context => {
    const document = context.document;
    const body = document.body;
    body.load('text');
    const scope = scopeRange(document, snapshot.scope);
    scope.load('text');
    document.load('changeTrackingMode');
    await context.sync();
    if (normalize(body.text) !== snapshot.body || normalize(scope.text) !== snapshot.text) {
      throw new Error('Текст или выделение изменились после отправки. Отправьте актуальный фрагмент или откройте копию.');
    }
    const structure = snapshot.scope === 'full'
      ? await documentRanges(context, body, plan) : plan.map(() => scope);
    const ranges = structure.map((range, index) =>
      range && normalize(range.text) === plan[index].old ? range : null);
    if (ranges.some(range => !range)) {
      const readMatches = plan.map((edit, index) => {
        if (ranges[index]) return null;
        const target = structure[index];
        return matchingRange(target && normalize(target.text).includes(edit.old) ? target : scope, edit);
      });
      await context.sync();
      for (const [index, select] of readMatches.entries()) if (select) ranges[index] = select();
    }
    if (ranges.some(range => !range)) {
      throw new Error('Word не смог найти точные границы правок. Откройте копию с исправлениями.');
    }
    for (const range of ranges) range.load('text');
    await context.sync();
    if (ranges.some((range, index) => normalize(range.text) !== plan[index].old)) {
      throw new Error('Найденный текст расходится с предпросмотром. Откройте копию с правками.');
    }
    const previous = document.changeTrackingMode;
    try {
      document.changeTrackingMode = 'TrackAll';
      await context.sync();
      for (const [index, edit] of plan.entries()) {
        const range = ranges[index];
        const revised = range.insertText(edit.new, 'Replace');
        if (edit.comment) revised.insertComment(edit.comment);
      }
      await context.sync();
    } finally {
      if (previous !== 'TrackAll') {
        document.changeTrackingMode = previous;
        await context.sync();
      }
    }
  });
}
