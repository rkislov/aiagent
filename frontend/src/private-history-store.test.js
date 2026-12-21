import assert from 'node:assert/strict';
import {test} from 'node:test';
import {deleteVault, hasVault, unlockVault} from './private-history-store.js';

// Node has WebCrypto but no IndexedDB. This test double serializes IDB
// transactions, clones values and commits staged changes only on success.
function memoryDatabase(t) {
  const data = {};
  const upgrades = [];
  let quota = false, version = 0;
  const matches = (key, range) => range.prefix.every((value, i) => JSON.parse(key)[i] === value);
  const db = {
    close() {},
    createObjectStore(name) {
      assert.equal(data[name], undefined);
      data[name] = new Map();
      upgrades.push(name);
    },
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
            const id = name === 'vaults' ? row.owner : name === 'dialogs' ? [row.owner, row.id]
              : [row.owner, row.id, row.fileId, row.index];
            return request(store => {
              store.set(JSON.stringify(id), structuredClone(row));
              return id;
            });
          }
          return {
            put, add:put,
            get: key => request(store => store.get(JSON.stringify(key))),
            getAll: range => request(store => [...store].filter(([key]) => matches(key, range)).map(([, row]) => row)),
            delete: key => request(store => {
              if (!key.prefix) return store.delete(JSON.stringify(key));
              for (const id of store.keys()) if (matches(id, key)) store.delete(id);
            }),
          };
        },
      };
      queueMicrotask(() => {
        const staged = Object.fromEntries(names.map(name => [name, new Map(data[name])]));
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
    open(name, requested) {
      const request = {result:db};
      queueMicrotask(() => {
        assert.equal(name, 'aiagent-private-history');
        assert.equal(requested, 2);
        if (version < requested) {
          request.onupgradeneeded({oldVersion:version});
          version = requested;
        }
        request.onsuccess();
      });
      return request;
    },
  };
  globalThis.IDBKeyRange = {bound: (prefix, end) => {
    assert.deepEqual(end, [...prefix, []]);
    return {prefix};
  }};
  t.after(() => Object.assign(globalThis, previous));
  return {
    header: owner => data.vaults.get(JSON.stringify(owner)),
    row: (owner, id) => data.dialogs.get(JSON.stringify([owner, id])),
    chunks: () => [...data.chunks.values()],
    v1(header, row) {
      version = 1;
      data.vaults = new Map([[JSON.stringify(header.owner), header]]);
      data.dialogs = new Map([[JSON.stringify([row.owner, row.id]), row]]);
    },
    upgrades,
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

test('opening a v1 database only adds chunks and preserves the existing verifier and dialog', async t => {
  const db = memoryDatabase(t);
  const {pbkdf2Sync, createCipheriv} = await import('node:crypto');
  const owner = 'local', generation = crypto.randomUUID(), salt = crypto.getRandomValues(new Uint8Array(16));
  const key = pbkdf2Sync(password, salt, 600_000, 32, 'sha256');
  function v1encrypt(purpose, data) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const cipher = createCipheriv('aes-256-gcm', key, iv);
    cipher.setAAD(Buffer.from(JSON.stringify(['aiagent-private-history', 1, owner, generation, ...purpose])));
    const ciphertext = Buffer.concat([cipher.update(data), cipher.final(), cipher.getAuthTag()]);
    return {iv, ciphertext};
  }
  const {id} = draft;
  const entry = {messages, updated:123};
  db.v1({owner, generation, salt, ...v1encrypt(['verifier'], 'aiagent-private-history')},
    {owner, id, version:3, ...v1encrypt(['dialog', id, 3], JSON.stringify(entry))});
  const vault = await unlockVault(owner, password);
  assert.deepEqual(db.upgrades, ['chunks']);
  const [before] = await vault.list();
  assert.deepEqual(before, {id, version:3, ...entry});
  assert.deepEqual(await vault.loadFiles(id, 3), []);
  await vault.save({...before, files:[new File(['new'], 'file.md')]});
  assert.equal(await (await vault.loadFiles(id, 4))[0].text(), 'new');
});

const block = 4 * 1024 * 1024;
const source = (text, name = 'Секретный файл.txt') =>
  new File([text], name, {type:'text/plain', lastModified:1700000000000});

test('file names stay encrypted, ordered snapshots reuse unmodified objects and release removed blocks', async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const doc = new File([new Uint8Array(block), 'end text'], 'Проект.doc', {type:'application/msword', lastModified:5});
  const other = source('personal data', doc.name), empty = source('');
  doc.arrayBuffer = assert.fail;
  const sliced = t.mock.method(doc, 'slice');
  const files = [doc, other, empty, doc];
  const first = await vault.save({...draft, files});
  assert.deepEqual(first.fileNames, files.map(file => file.name));
  assert.equal('files' in first, false);
  assert.deepEqual(await vault.list(), [first]);
  assert.equal(sliced.mock.callCount(), 2);
  const blocks = db.chunks();
  assert.equal(blocks.length, 3);
  assert.equal(new Set(blocks.map(item => Buffer.from(item.iv).toString('hex'))).size, 3);
  for (const item of blocks) {
    assert.deepEqual(Object.keys(item).sort(), ['ciphertext', 'fileId', 'id', 'index', 'iv', 'owner']);
    assert.ok(item.ciphertext instanceof Blob && item.ciphertext.size <= block + 16);
    assert.equal(Buffer.from(await item.ciphertext.arrayBuffer()).includes('personal data'), false);
  }
  const second = await vault.save({...first, files});
  assert.equal(sliced.mock.callCount(), 2);
  assert.deepEqual(db.chunks(), blocks);
  await assert.rejects(vault.loadFiles(first.id, first.version), {code:'conflict'});
  const reopened = await unlockVault('local', password);
  const restored = await reopened.loadFiles(second.id, second.version);
  const metadata = list => list.map(({name, type, lastModified, size}) => ({name, type, lastModified, size}));
  assert.deepEqual(metadata(restored), metadata(files));
  assert.equal(await restored[0].slice(block).text(), 'end text');
  assert.equal(await restored[1].text(), 'personal data');
  assert.equal(await restored[2].text(), '');
  restored[1].slice = assert.fail;
  const third = await reopened.save({...second, files:[restored[1], restored[2]]});
  assert.deepEqual(db.chunks(), [blocks[2]]);
  const fourth = await reopened.save(third);
  assert.deepEqual(fourth.fileNames, third.fileNames);
  const fifth = await reopened.save({...fourth, files:[]});
  assert.equal('fileNames' in fifth, false);
  assert.deepEqual(db.chunks(), []);
  assert.deepEqual(await reopened.loadFiles(fifth.id, fifth.version), []);
});

test('files and dialog commit together on quota, CAS conflicts, remove, clear and reset', async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const tab = await unlockVault('local', password);
  const other = await unlockVault('another', password, true);
  const first = await vault.save({...draft, files:[source('old')]});
  db.full(true);
  await assert.rejects(vault.save({...first, files:[source('quota')]}), {code:'quota'});
  db.full(false);
  assert.equal(await (await vault.loadFiles(first.id, 1))[0].text(), 'old');
  const attempts = await Promise.allSettled([vault.save({...first, files:[source('A')]}),
    tab.save({...first, files:[source('B')]})]);
  assert.equal(attempts.find(a => a.status === 'rejected').reason.code, 'conflict');
  assert.equal(db.chunks().length, 1);
  assert.equal(await (await tab.loadFiles(first.id, 2))[0].text(), attempts[0].value ? 'A' : 'B');
  await vault.save({...draft, id:'independent', files:[source('second')]});
  await other.save({...draft, files:[source('other owner')]});
  await vault.remove(first.id, 2);
  assert.equal(db.chunks().length, 2);
  await assert.rejects(tab.loadFiles(first.id, 2), {code:'conflict'});
  await vault.clear();
  assert.equal(db.chunks().length, 1);
  await assert.rejects(tab.loadFiles('independent', 1), {code:'stale'});
  await vault.save({...draft, files:[source('new')]});
  await deleteVault('local');
  assert.equal(db.chunks().length, 1);
  await assert.rejects(vault.loadFiles(first.id, 1), {code:'stale'});
  assert.equal(await (await other.loadFiles(first.id, 1))[0].text(), 'other owner');
  other.lock();
  await assert.rejects(other.loadFiles(first.id, 1), {code:'stale'});
});

test('GCM rejects substituted blocks across file ids, positions and dialogs', async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const a = source(new Uint8Array(2 * block)), b = source(new Uint8Array(block));
  await vault.save({...draft, files:[a, b]});
  await vault.save({...draft, id:'elsewhere', files:[b]});
  const [original, ...others] = db.chunks();
  for (const {iv, ciphertext} of others) {
    Object.assign(original, {iv, ciphertext});
    await assert.rejects(vault.loadFiles(draft.id, 1), {code:'corrupt'});
  }
  assert.equal((await vault.list()).length, 2);
  await vault.remove(draft.id, 1);
  assert.equal(db.chunks().length, 1);
});

test('a concurrent removal during file decryption cannot revive the dialog', async t => {
  memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  await vault.save({...draft, files:[source('remove')]});
  const read = Blob.prototype.arrayBuffer;
  t.mock.method(Blob.prototype, 'arrayBuffer', async function () {
    await vault.remove(draft.id, 1);
    return read.call(this);
  }, {times:1});
  await assert.rejects(vault.loadFiles(draft.id, 1), {code:'conflict'});
  assert.deepEqual(await vault.list(), []);
});

test('200 MiB source round-trips through bounded slices', {skip:!process.env.TEST_PRIVATE_200MIB}, async t => {
  const db = memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  const part = new Blob([new Uint8Array(block - 3), 'end']);
  const file = new File(Array(50).fill(part), 'large.pdf');
  const tooLarge = new File([file, '!'], 'oversized.pdf');
  await assert.rejects(vault.save({...draft, files:[tooLarge]}), {code:'size'});
  file.arrayBuffer = assert.fail;
  await vault.save({...draft, files:[file]});
  assert.equal(db.chunks().length, 50);
  const [restored] = await vault.loadFiles(draft.id, 1);
  assert.equal(restored.size, 200 * 1024 * 1024);
  assert.equal(await restored.slice(-3).text(), 'end');
});

test('history Passkey wraps the existing key, preserves documents, checks account and never transmits PRF', async t=>{
  const {configureHistoryKey, unlockHistoryKey, historyAccess} = await import('./private-history-store.js');
  const {historyKey} = await import('./history-passkey.js');
  const db=memoryDatabase(t);
  const owner='user-one', id='Y3JlZGVudGlhbA';
  const file=new File(['source content'],'file.docx');
  const vault=await unlockVault(owner,password,true);
  const row=await vault.save({...draft,files:[file]});
  vault.lock();
  const original=structuredClone(db.row(owner,row.id));
  const options={allowCredentials:[{id},{id:'YW5vdGhlcg'}]};
  let account='one', secret=32, verified=0;
  async function api(path,{body}) {
    const data=JSON.parse(body);
    if (path.endsWith('/options')) return options;
    assert.equal(path,'/passkeys/history/verify');
    assert.deepEqual(Object.keys(data.credential).sort(),['id','rawId','response','type']);
    assert(!/prf|results|extension|file.docx|source content/i.test(body));
    assert(!body.includes(password));
    verified++;
    return {user:account};
  }
  async function authenticate(salt,credentialId) {
    return historyKey(api,owner,salt,credentialId,async ({optionsJSON:o})=>{
      assert.equal(o.userVerification,'required');
      assert.equal(o.extensions.prf.eval.first.byteLength,32);
      if(credentialId)assert.deepEqual(o.allowCredentials,[{id}]);
      return {id,rawId:id,response:{signature:'sig'},type:'public-key',
        clientExtensionResults:{prf:{results:{first:new Uint8Array(32).fill(secret)}}}};
    });
  }
  await assert.rejects(configureHistoryKey(owner,'incorrect phrase',authenticate),{code:'password'});
  assert.equal(verified,0);
  await configureHistoryKey(owner,password,authenticate);
  assert.deepEqual(await historyAccess(owner),{exists:true,linked:true});
  assert.deepEqual(db.row(owner,row.id),original);
  assert.equal(db.header(owner).passkey.wrapped.byteLength,48);
  const opened=await unlockHistoryKey(owner,authenticate);
  assert.deepEqual(await opened.list(),[row]);
  assert.equal(await (await opened.loadFiles(row.id,row.version))[0].text(),'source content');
  account='two';
  await assert.rejects(unlockHistoryKey(owner,authenticate),/Учётная запись/);
  account='one';secret=55;
  await assert.rejects(unlockHistoryKey(owner,authenticate),{code:'passkey'});
  secret=32;
  await opened.clear();
  assert.deepEqual(await (await unlockHistoryKey(owner,authenticate)).list(),[]);
  await assert.rejects(unlockHistoryKey(owner,async (...args)=>{
    const proof=await authenticate(...args);
    await configureHistoryKey(owner,password,null);
    return proof;
  }),{code:'stale'});
  await assert.rejects(unlockHistoryKey(owner,authenticate),{code:'passkey'});
  assert.deepEqual(await (await unlockVault(owner,password)).list(),[]);
});

test('unsupported or cancelled Passkey does not replace the password or send extension data',async t=>{
  const {configureHistoryKey,historyAccess} = await import('./private-history-store.js');
  const {historyKey}=await import('./history-passkey.js');
  memoryDatabase(t);
  const owner='user-one';
  (await unlockVault(owner,password,true)).lock();
  const api=async path=>{
    assert.equal(path,'/passkeys/history/options');
    return {allowCredentials:[{id:'one'}]};
  };
  await assert.rejects(configureHistoryKey(owner,password,salt=>historyKey(api,owner,salt,null,async()=>({}))),/PRF/);
  await assert.rejects(configureHistoryKey(owner,password,salt=>historyKey(api,owner,salt,null,async()=>{
    throw new DOMException('cancelled','NotAllowedError');
  })),/отменена/);
  assert.deepEqual(await historyAccess(owner),{exists:true,linked:false});
  assert.deepEqual(await (await unlockVault(owner,password)).list(),[]);
});

test('private history reports bounded progress and stops when the dialog closes', async t => {
  memoryDatabase(t);
  const vault = await unlockVault('local', password, true);
  for (let i = 0; i < 10; i++) await vault.save({...draft, id:crypto.randomUUID()});
  const controller = new AbortController();
  const updates = [];
  await assert.rejects(vault.list({signal:controller.signal, onProgress(done, total) {
    updates.push([done, total]);
    controller.abort();
  }}), {name:'AbortError'});
  assert.deepEqual(updates, [[4,10]]);
  const rows = await vault.list({onProgress:(done, total) => updates.push([done, total])});
  assert.equal(rows.length, 10);
  assert.deepEqual(updates.slice(1), [[4,10],[8,10],[10,10]]);
  assert.ok(rows.every((row, i) => !i || row.updated <= rows[i - 1].updated));
});
