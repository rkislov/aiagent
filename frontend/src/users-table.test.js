import test from 'node:test';
import assert from 'node:assert/strict';
import {directoryRows} from './users-table.js';

const users = [
  {id: 'a', username: 'test10', admin: 0, disabled: 0, enrolled: 0, active_sessions: 2},
  {id: 'b', username: 'test2', admin: 1, disabled: 0, enrolled: 1, active_sessions: 12},
  {id: 'c', username: 'ldap:Тест', admin: 0, disabled: 1, enrolled: 1, active_sessions: 0},
];
const groups = [
  {id: 'g1', name: 'ИТ', members: ['a', 'b']},
  {id: 'g2', name: 'Юристы', members: ['a', 'c']},
];
const ids = (key, descending = false) =>
  directoryRows(users, groups, '', 'all', {key, descending}).map(row => row.id);

test('account sorting uses labels, numeric session counts and stable login order', () => {
  assert.deepEqual(ids('username'), ['c', 'b', 'a']);
  assert.deepEqual(ids('username', true), ['a', 'b', 'c']);
  assert.deepEqual(ids('active_sessions', true), ['b', 'a', 'c']);
  assert.deepEqual(ids('groups'), ['b', 'a', 'c']);
  assert.deepEqual(ids('admin'), ['b', 'c', 'a']);
  assert.deepEqual(ids('disabled'), ['b', 'a', 'c']);
  assert.deepEqual(ids('enrolled'), ['c', 'b', 'a']);
  assert.deepEqual(users.map(row => row.id), ['a', 'b', 'c']);
});

test('group, status and role filters work with case-insensitive search', () => {
  const select = (filter, query = '') => directoryRows(users, groups, query, filter, {key:'username'});
  assert.equal(select('g2', ' TEST ')[0].groups, 'ИТ · Юристы');
  assert.equal(select('admins')[0].id, 'b');
  assert.equal(select('blocked', 'тест')[0].id, 'c');
  assert.deepEqual(select('g1', 'ldap:'), []);
  assert.equal(directoryRows(users, null, '', 'all', {key:'username'}).length, 3);
});
