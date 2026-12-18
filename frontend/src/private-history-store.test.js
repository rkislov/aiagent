import assert from 'node:assert/strict';
import {test} from 'node:test';
import {deleteVault, hasVault, unlockVault} from './private-history-store.js';

// Node has WebCrypto but no IndexedDB. This test double serializes IDB
// transactions, clones values and commits staged changes only on success.
function memoryDatabase(t) {
  const data = {vaults:new Map(), dialogs:new Map()};
  let quota = false;
  const db = {
    close() {},
    createObjectStore() {},
    transaction(names, mode) {
      const jobs = [];
      let aborted = false;
      const tx = {
        abort() { aborted = true; },
        objectStore(name) {
          assert.ok(names.includes(name));
          function request(operation) {
            const req = {};
            jobs.push(staged => {
              req.result = structuredClone(operation(staged[name]));
              req.onsuccess?.();
            });
            return req;
          }
          function put(row) {
            const id = name === 'vaults' ? row.owner : [row.owner, row.id];
            return request(store => store.set(JSON.stringify(id), structuredClone(row)) && id);
          }
          return {
            put, add:put,
            get: key => request(store => store.get(JSON.stringify(key))),
            getAll: range => request(store => [...store.values()].filter(row => row.owner === range.owner)),
            delete: key => request(store => {
              if (!key.owner) return store.delete(JSON.stringify(key));
              for (const [id, row] of store) if (row.owner === key.owner) store.delete(id);
            }),
          };
        },
      };
      queueMicrotask(() => {
        const staged = {vaults:new Map(data.vaults), dialogs:new Map(data.dialogs)};
        while (jobs.length && !aborted) jobs.shift()(staged);
        if (quota && mode === 'readwrite') {
          tx.error = new DOMException('storage limit', 'QuotaExceededError');
          aborted = true;
        }
        if (aborted) return tx.onabort();
        if (mode === 'readwrite') Object.assign(data, staged);
        tx.oncomplete();
      });
      return tx;
    },
  };
  const previous = {indexedDB:globalThis.indexedDB, IDBKeyRange:globalThis.IDBKeyRange};
  globalThis.indexedDB = {
    open() {
      const request = {result:db};
      queueMicrotask(() => request.onsuccess());
      return request;
    },
  };
  globalThis.IDBKeyRange = {bound: ([owner]) => ({owner})};
  t.after(() => Object.assign(globalThis, previous));
  return {
    header: owner => data.vaults.get(JSON.stringify(owner)),
    row: (owner, id) => data.dialogs.get(JSON.stringify([owner, id])),
    full: value => { quota = value; },
  };
}

const password = 'Случайная фраза 628';
const messages = [{role:'user', text:'Закрытый проект'}, {role:'assistant', file:'План.pptx', base64:'AAABBBCCC'}];
const draft = {id:crypto.randomUUID(), version:0, messages};

test('create requires a strong phrase, concurrent creation cannot replace the verifier, wrong phrase fails', async t => {
  const db = memoryDatabase(t);
  assert.equal(await hasVault('local'), false);
  await assert.rejects(unlockVault('local', password), {code:'missing'});
  await assert.rejects(unlockVault('local', '😀'.repeat(9), true), {code:'weak'});
  await assert.rejects(unlockVault('local', '         q', true), {code:'weak'});
  assert.equal(await hasVault('local'), false);
  const attempts = await Promise.allSettled([unlockVault('local', password, true), unlockVault('local', password, true)]);
  assert.equal(attempts.filter(a => a.status === 'fulfilled').length, 1);
  assert.equal(attempts.find(a => a.status === 'rejected').reason.code, 'exists');
  assert.equal(await hasVault('local'), true);
  await assert.rejects(unlockVault('local', 'incorrect phrase', true), {code:'exists'});
  await assert.rejects(unlockVault('local', 'incorrect phrase'), {code:'password'});
  assert.deepEqual(await (await unlockVault('local', password)).list(), []);
  new Uint8Array(db.header('local').ciphertext)[0] ^= 1;
  await assert.rejects(unlockVault('local', password), {code:'password'});
});

test('a standard PBKDF2-SHA256 derivation and AES-256-GCM decrypt the on-disk verifier', async t => {
  const db = memoryDatabase(t);
  await unlockVault('local', password, true);
  const {salt, generation, iv, ciphertext} = db.header('local');
  const {pbkdf2Sync, createDecipheriv} = await import('node:crypto');
  const key = pbkdf2Sync(password, salt, 600_000, 32, 'sha256');
  const decipher = createDecipheriv('aes-256-gcm', key, iv);
  const bytes = Buffer.from(ciphertext);
  decipher.setAuthTag(bytes.subarray(-16));
  decipher.setAAD(Buffer.from(JSON.stringify(['aiagent-private-history', 1, 'local', generation, 'verifier'])));
  const plain = Buffer.concat([decipher.update(bytes.subarray(0, -16)), decipher.final()]);
  assert.equal(plain.toString(), 'aiagent-private-history');
});

test('encrypted history round-trips attachments, uses fresh IVs, isolates owners and sorts by last change', async t => {
  const db = memoryDatabase(t);
  const local = await unlockVault('local', password, true);
  const other = await unlockVault('user-id', password, true);
  const header = db.header('local');
  assert.deepEqual(Object.keys(header).sort(), ['ciphertext', 'generation', 'iv', 'owner', 'salt']);
  assert.equal(header.salt.length, 16);
  assert.notDeepEqual(header.salt, db.header('user-id').salt);
  const first = await local.save(draft);
  const stored = db.row('local', draft.id);
  assert.deepEqual(Object.keys(stored).sort(), ['ciphertext', 'id', 'iv', 'owner', 'version']);
  assert.equal(stored.iv.length, 12);
  assert.notDeepEqual(stored.iv, header.iv);
  const bytes = Buffer.from(stored.ciphertext);
  for (const secret of [password, messages[0].text, messages[1].file, messages[1].base64]) {
    assert.equal(bytes.includes(secret), false);
  }
  assert.equal(first.version, 1);
  assert.equal(Number.isSafeInteger(first.updated), true);
  assert.deepEqual(await other.list(), []);
  const fromOther = await other.save({...draft, messages:[]});
  const second = await local.save({...draft, id:crypto.randomUUID()});
  await new Promise(resolve => setTimeout(resolve, 5));
  const changed = await local.save(first);
  assert.equal(changed.version, 2);
  assert.notDeepEqual(db.row('local', draft.id).iv, stored.iv);
  const reopened = await unlockVault('local', password);
  assert.deepEqual(await reopened.list(), [changed, second]);
  assert.deepEqual(changed.messages, messages);
  reopened.lock();
  await assert.rejects(reopened.list(), {code:'stale'});
  await assert.rejects(reopened.save(changed), {code:'stale'});
  await deleteVault('local');
  assert.deepEqual(await other.list(), [fromOther]);
});

test('compare-and-swap prevents silent overwrites, lost updates and resurrection after removal', async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const tab = await unlockVault('local', password);
  const initial = await vault.save(draft);
  await assert.rejects(tab.save(draft), {code:'conflict'});
  const attempts = await Promise.allSettled([vault.save(initial), tab.save({...initial, messages:[]})]);
  const winner = attempts.find(a => a.status === 'fulfilled').value;
  assert.equal(attempts.find(a => a.status === 'rejected').reason.code, 'conflict');
  await assert.rejects(vault.remove(initial.id, initial.version), {code:'conflict'});
  assert.deepEqual(await tab.list(), [winner]);
  db.full(true);
  await assert.rejects(vault.save(winner), {code:'quota'});
  db.full(false);
  assert.deepEqual(await tab.list(), [winner]);
  await vault.remove(winner.id, winner.version);
  await assert.rejects(tab.save(winner), {code:'conflict'});
  assert.deepEqual(await tab.list(), []);
});

test('clearing rotates the generation and resetting rejects all old sessions, even with the same phrase', async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const tab = await unlockVault('local', password);
  const first = await vault.save(draft);
  const generation = db.header('local').generation;
  await vault.clear();
  assert.notEqual(db.header('local').generation, generation);
  assert.deepEqual(await vault.list(), []);
  await assert.rejects(vault.save(first), {code:'conflict'});
  await assert.rejects(tab.save(draft), {code:'stale'});
  await assert.rejects(tab.clear(), {code:'stale'});
  const second = await vault.save(draft);
  assert.deepEqual(await (await unlockVault('local', password)).list(), [second]);
  await deleteVault('local');
  assert.equal(await hasVault('local'), false);
  await assert.rejects(vault.list(), {code:'stale'});
  const clean = await unlockVault('local', password, true);
  await assert.rejects(vault.remove(second.id, second.version), {code:'stale'});
  await assert.rejects(vault.save(draft), {code:'stale'});
  assert.deepEqual(await clean.list(), []);
});

test('AES-GCM rejects changed ciphertext, altered versions and records copied across ids or owners', async t => {
  const db = memoryDatabase(t);
  const own = await unlockVault('local', password, true);
  const other = await unlockVault('user-id', password, true);
  await own.save(draft);
  await own.save({...draft, id:'other'});
  await other.save(draft);
  const original = db.row('local', draft.id);
  const target = db.row('local', 'other');
  Object.assign(target, {iv:original.iv, ciphertext:original.ciphertext});
  await assert.rejects(own.list(), {code:'corrupt'});
  await own.remove('other', 1);
  original.version++;
  await assert.rejects(own.list(), {code:'corrupt'});
  original.version--;
  Object.assign(db.row('user-id', draft.id), {iv:original.iv, ciphertext:original.ciphertext});
  await assert.rejects(other.list(), {code:'corrupt'});
  new Uint8Array(original.ciphertext)[0] ^= 1;
  await assert.rejects(own.list(), {code:'corrupt'});
});
