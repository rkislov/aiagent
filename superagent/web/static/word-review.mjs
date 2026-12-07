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

export function planWordEdits(snapshot, edits, patches, correctedAnchors = {}) {
  if (snapshot.scope === 'selection' && !uniqueText(snapshot.body, snapshot.text)) {
    throw new Error('В документе есть одинаковые выделения. Откройте копию с правками.');
  }
  const plan = edits.flatMap((item, index) => {
    const edit = {...item, old: correctedAnchors[index] ?? item.old};
    const patch = patches?.[index];
    if (patch?.length === 0 && edit.old === edit.new && !edit.comment) return [];
    const old = normalize(edit.old);
    const start = snapshot.text.indexOf(old);
    const unique = uniqueText(snapshot.text, old);
    if (!unique && (start === -1 || snapshot.scope !== 'full' || !/^(paragraph\/\d+|table\/\d+\/\d+\/\d+)$/.test(edit.path))) {
      throw new Error('Word не может однозначно определить место одной из правок. Откройте копию с правками.');
    }
    const changes = patches ? reviewChanges(edit, old, patch) : [[0, old.length, edit.new]];
    return [{...edit, old, start: unique ? start : null, changes}];
  });
  checkOverlap(plan.filter(edit => edit.start !== null));
  return plan;
}

function checkOverlap(plan) {
  plan.sort((a, b) => b.start - a.start);
  if (plan.some((edit, index) => index > 0 && edit.start + edit.old.length > plan[index - 1].start)) {
    throw new Error('В правках есть пересекающиеся фрагменты. Откройте копию с правками.');
  }
}

function reviewChanges(edit, old, patch) {
  // The server counts Unicode characters while Word text uses UTF-16 offsets.
  const offsets = [0];
  let previous = '';
  for (const char of edit.old) {
    offsets.push(offsets.at(-1) + (char === '\n' && previous === '\r' ? 0 : normalize(char).length));
    previous = char;
  }
  const changes = patch.map(([start, end, value]) => [offsets[start], offsets[end], value]);
  let cursor = 0;
  let revised = '';
  for (const [start, end, value] of changes) {
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < cursor || end < start || end > old.length) {
      throw new Error('Не удалось сверить границы исправлений. Откройте копию с правками.');
    }
    revised += old.slice(cursor, start) + normalize(value);
    cursor = end;
  }
  if (!changes.length || revised + old.slice(cursor) !== normalize(edit.new)) {
    throw new Error('Исправления расходятся с предпросмотром. Откройте копию с правками.');
  }
  return changes;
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

async function revisionRanges(context, entries) {
  const operations = entries.flatMap(({edit, range}) => [...edit.changes].reverse().map(([start, end, value]) => {
    const text = edit.old.slice(start, end);
    const operation = {edit, value, text, range: null, candidates: []};
    if (text === edit.old) {
      operation.range = range;
    } else if (start === end && (start === 0 || start === edit.old.length)) {
      operation.range = range.getRange(start === 0 ? 'Start' : 'End');
    } else {
      const anchor = text || String.fromCodePoint(edit.old.codePointAt(start));
      operation.search = searchLiteral(anchor).length <= 240 && !anchor.includes('\n')
        ? range.search(searchLiteral(anchor), {matchCase: true}).load('items/text')
        : null;
      operation.outer = range;
      operation.prefix = edit.old.slice(0, start);
    }
    return operation;
  }));
  if (!operations.some(operation => !operation.range)) return operations;
  await context.sync();
  for (const operation of operations) {
    if (operation.range || !operation.search || operation.search.items.length > 200) continue;
    const start = operation.outer.getRange('Start');
    operation.candidates = operation.search.items.map(match => {
      const point = match.getRange('Start');
      return {range: operation.text ? match : point, prefix: start.expandTo(point).load('text')};
    });
  }
  await context.sync();
  for (const operation of operations) {
    if (operation.range) continue;
    const matches = operation.candidates.filter(candidate => normalize(candidate.prefix.text) === operation.prefix);
    if (matches.length !== 1) {
      throw new Error('Word не смог выделить точное место исправления. Откройте копию с правками.');
    }
    operation.range = matches[0].range;
    operation.range.load('text');
  }
  await context.sync();
  if (operations.some(operation => operation.search && normalize(operation.range.text) !== operation.text)) {
    throw new Error('Найденный текст расходится с предпросмотром. Откройте копию с правками.');
  }
  return operations;
}

export async function applyWordEdits(snapshot, edits, patches, correctedAnchors) {
  const plan = planWordEdits(snapshot, edits, patches, correctedAnchors);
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
        if (target && normalize(target.text).includes(edit.old)) return matchingRange(target, edit);
        return edit.start === null ? null : matchingRange(scope, edit);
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
    const entries = plan.map((edit, index) => ({edit, range: ranges[index]}));
    const unresolved = entries.filter(({edit}) => edit.start === null);
    if (unresolved.length) {
      const start = scope.getRange('Start');
      const prefixes = unresolved.map(({range}) => start.expandTo(range.getRange('Start')).load('text'));
      await context.sync();
      unresolved.forEach(({edit}, index) => {
        const prefix = normalize(prefixes[index].text);
        if (!snapshot.text.startsWith(prefix + edit.old)) {
          throw new Error('Word не может проверить позицию правки. Откройте копию с правками.');
        }
        edit.start = prefix.length;
      });
    }
    checkOverlap(plan);
    entries.sort((a, b) => b.edit.start - a.edit.start);
    const operations = await revisionRanges(context, entries);
    const previous = document.changeTrackingMode;
    try {
      document.changeTrackingMode = 'TrackAll';
      await context.sync();
      const commentRanges = new Map();
      for (const {edit, range, value} of operations) {
        const revised = range.insertText(value, 'Replace');
        if (edit.comment) {
          const previousRange = commentRanges.get(edit);
          commentRanges.set(edit, previousRange ? revised.expandTo(previousRange) : revised);
        }
      }
      for (const [edit, range] of commentRanges) range.insertComment(edit.comment);
      await context.sync();
    } finally {
      if (previous !== 'TrackAll') {
        document.changeTrackingMode = previous;
        await context.sync();
      }
    }
  });
}
