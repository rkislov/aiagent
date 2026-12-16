// One output block can contain hundreds of inline edits. Bound both the
// number of blocks and the number of spans mounted on any one page.
export function diffPages(rows, changesOnly) {
  const pages = [];
  const changes = [];
  let page, runs = 0;
  let previous = -1;
  for (const [index, row] of rows.entries()) {
    if (row.kind !== 'equal') changes.push(index);
    else if (changesOnly) continue;
    if (!page || page.length >= 100 || runs + row.runs.length > 2000) {
      page = [];
      pages.push(page);
      runs = 0;
    }
    page.push({index, skipped:index - previous - 1});
    previous = index;
    runs += row.runs.length;
  }
  return {pages, changes};
}

// Stable document indices let the reader switch views and navigate even if
// a full-text page contains no edits at all.
export function changePosition(changes, anchor) {
  if (!changes.length) return {number:0,previous:null,next:null};
  const start = changes.findIndex(i => i >= anchor);
  const current = changes[start] === anchor;
  return {
    number:current ? start + 1 : 0,
    previous:changes[(start > 0 ? start : changes.length) - 1],
    next:changes[current ? start + 1 : start] ?? changes[0],
  };
}
