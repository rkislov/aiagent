import test from 'node:test';
import assert from 'node:assert/strict';
import {changePosition, diffPages} from './document-diff.js';

const row = (kind = 'equal', runs = 1) => ({kind, runs:Array(runs).fill(['text', 'пример'])});

test('folded gaps preserve their original positions and edits remain in order', () => {
  const rows = [row(),row('replace'),row('delete'),row(),row(),row('insert'),row()];
  const {changes,pages} = diffPages(rows,true);
  assert.deepEqual(changes,[1,2,5]);
  assert.deepEqual(pages,[[{index:1,skipped:1},{index:2,skipped:0},{index:5,skipped:2}]]);
  assert.deepEqual(diffPages(rows,false).pages[0],rows.map((_,index)=>({index,skipped:0})));
  assert.deepEqual(diffPages([],false),{pages:[],changes:[]});
});

test('change navigation wraps and can start inside a gap or an unchanged page', () => {
  const changes = [4,140,200];
  assert.deepEqual(changePosition(changes,4),{number:1,previous:200,next:140});
  assert.deepEqual(changePosition(changes,200),{number:3,previous:140,next:4});
  assert.deepEqual(changePosition(changes,67),{number:0,previous:4,next:140});
  for (const anchor of [0,201]) {
    assert.deepEqual(changePosition(changes,anchor),{number:0,previous:200,next:4});
  }
  assert.deepEqual(changePosition([0],0),{number:1,previous:0,next:0});
  assert.deepEqual(changePosition([],0),{number:0,previous:null,next:null});
});

test('large comparisons are paged by both text blocks and inline runs', () => {
  const rows = [row('replace',850),row('replace',900),row('replace',700),...Array(320).fill(row())];
  const {pages} = diffPages(rows,false);
  assert.equal(pages[0].length,2);
  assert.deepEqual(pages.flat().map(item=>item.index),rows.map((_,index)=>index));
  assert.ok(pages.every(p=>p.length<=100&&p.reduce((n,r)=>n+rows[r.index].runs.length,0)<=2000));
});
