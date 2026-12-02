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
  if (searchLiteral(edit.old).length <= 240) {
    const matches = search(edit.old);
    return () => {
      if (matches.items.length !== 1) return null;
      return matches.items[0];
    };
  }
  // Use two exact anchors so Word's Find limit does not truncate the clause.
  const first = search(edit.old.slice(0, 110));
  const last = search(edit.old.slice(-110));
  return () => {
    if (first.items.length !== 1 || last.items.length !== 1) return null;
    return first.items[0].expandTo(last.items[0]);
  };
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
    const selectors = plan.map(edit => matchingRange(scope, edit));
    await context.sync();
    const ranges = selectors.map(select => select());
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
