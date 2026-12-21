// The header also holds optional local WebAuthn wrapping metadata.
// Questions, answers, dates, attachments and names stay inside authenticated ciphertext.
const DATABASE = 'aiagent-private-history';
const FILE_LIMIT = 200 * 1024 * 1024;
const BLOCK = 4 * 1024 * 1024;
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', {fatal:true});
const errors = {
  storage: 'Браузер не смог открыть локальную историю. Проверьте доступ к хранилищу и подключение по HTTPS.',
  quota: 'В браузере не хватает места для сохранения приватной истории.',
  weak: 'Используйте парольную фразу длиной не менее 10 символов.',
  password: 'Не удалось открыть историю. Проверьте парольную фразу.',
  missing: 'Для этой учётной записи в браузере ещё нет приватной истории.',
  exists: 'Приватная история уже создана. Войдите с существующей парольной фразой.',
  conflict: 'Диалог изменён или удалён в другой вкладке. Откройте актуальную версию.',
  stale: 'Приватная история заблокирована или сброшена. Откройте её заново.',
  passkey: 'Не удалось расшифровать историю этим ключом. Используйте парольную фразу.',
  corrupt: 'Не удалось проверить целостность приватной истории.',
  invalid: 'Недопустимые данные приватной истории.',
  size: 'В приватной истории можно сохранить файлы размером до 200 МиБ каждый.',
};

class VaultError extends Error {
  constructor(code) {
    super(errors[code]);
    this.code = code;
  }
}

function storageError(error) {
  if (error instanceof VaultError) return error;
  return new VaultError(error?.name === 'QuotaExceededError' ? 'quota' : 'storage');
}

function validId(id) {
  return typeof id === 'string' && Boolean(id.trim());
}

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 2);
    request.onupgradeneeded = ({oldVersion}) => {
      if (oldVersion < 1) {
        request.result.createObjectStore('vaults', {keyPath:'owner'});
        request.result.createObjectStore('dialogs', {keyPath:['owner','id']});
      }
      if (oldVersion < 2) {
        request.result.createObjectStore('chunks', {keyPath:['owner','id','fileId','index']});
      }
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => resolve(request.result);
  });
}

// Keep all checks and writes in one transaction. No async crypto or awaits
// inside IDB callbacks: some browsers auto-commit as soon as the queue empties.
async function transaction(owner, mode, action) {
  if (!validId(owner)) throw new VaultError('invalid');
  let db;
  try {
    db = await openDatabase();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(['vaults', 'dialogs', 'chunks'], mode);
      const vaults = tx.objectStore('vaults');
      const dialogs = tx.objectStore('dialogs');
      const chunks = tx.objectStore('chunks');
      let result, failure;
      tx.oncomplete = () => resolve(result);
      tx.onabort = () => reject(failure || tx.error);
      function read(request, next) {
        request.onsuccess = () => {
          try {
            result = next(request.result);
          } catch (error) {
            failure = error;
            tx.abort();
          }
        };
      }
      read(vaults.get(owner), header => action(header, {vaults, dialogs, chunks, read}));
    });
  } catch (error) {
    throw storageError(error);
  } finally {
    db?.close();
  }
}

// String and numeric key parts sort before the array sentinel.
const prefix = (...parts) => IDBKeyRange.bound(parts, [...parts, []]);
const getHeader = owner => transaction(owner, 'readonly', header => header);
const randomBytes = size => crypto.getRandomValues(new Uint8Array(size));

export function deriveKey(password, salt) {
  return passwordKey(password, salt, false);
}

async function passwordKey(password, salt, extractable) {
  const bytes = encoder.encode(password);
  try {
    const material = await crypto.subtle.importKey('raw', bytes, 'PBKDF2', false, ['deriveKey']);
    return await crypto.subtle.deriveKey(
      {name:'PBKDF2', salt, iterations:600_000, hash:'SHA-256'}, material,
      {name:'AES-GCM', length:256}, extractable, ['encrypt','decrypt'],
    );
  } finally {
    bytes.fill(0);
  }
}

function params({owner, generation}, iv, record, fileId, index) {
  // Keep the original verifier and dialog AAD when upgrading a v1 database.
  // Blocks follow the immutable file id, independent of the dialog revision.
  const purpose = fileId ? ['source', record.id, fileId, index]
    : record ? ['dialog', record.id, record.version] : ['verifier'];
  const additionalData = encoder.encode(JSON.stringify([DATABASE, 1, owner, generation, ...purpose]));
  return {name:'AES-GCM', iv, additionalData};
}

async function seal(key, header, text, record) {
  const iv = randomBytes(12);
  const bytes = encoder.encode(text);
  try {
    const ciphertext = await crypto.subtle.encrypt(params(header, iv, record), key, bytes);
    return {iv, ciphertext};
  } finally {
    bytes.fill(0);
  }
}

async function unseal(key, header, record) {
  const {iv, ciphertext} = record || header;
  try {
    const bytes = new Uint8Array(await crypto.subtle.decrypt(params(header, iv, record), key, ciphertext));
    try {
      return decoder.decode(bytes);
    } finally {
      bytes.fill(0);
    }
  } catch {
    throw new VaultError(record ? 'corrupt' : 'password');
  }
}

async function newHeader(owner, key, salt) {
  const header = {owner, generation:crypto.randomUUID(), salt};
  return {...header, ...await seal(key, header, DATABASE)};
}

function checkSession(expected, current, key) {
  if (!key || !current || expected.owner !== current.owner || expected.generation !== current.generation) {
    throw new VaultError('stale');
  }
}

export async function hasVault(owner) {
  return Boolean(await getHeader(owner));
}

export async function historyAccess(owner) {
  const header = await getHeader(owner);
  return {exists:!!header, linked:!!header?.passkey};
}

function wrappingParams(header, binding) {
  // Salt is stable across "clear conversations", but fresh after a full reset.
  const additionalData = encoder.encode(JSON.stringify([
    DATABASE, 'passkey-v1', header.owner, [...header.salt], binding.id, [...binding.salt],
  ]));
  return {name:'AES-GCM', iv:binding.iv, additionalData};
}

function checkBinding(header, current, key) {
  checkSession(header, current, key);
  if (header.passkey?.revision !== current.passkey?.revision) throw new VaultError('stale');
}

export async function configureHistoryKey(owner, phrase, authenticate) {
  const header = await getHeader(owner);
  if (!header) throw new VaultError('missing');
  // Derive a disposable wrappable key only for enrolment. Sessions never
  // receive an exportable key, and the password itself is never persisted.
  const key = await passwordKey(phrase,header.salt,!!authenticate);
  if (await unseal(key,header)!==DATABASE) throw new VaultError('password');
  let binding;
  if (authenticate) {
    const salt = randomBytes(32);
    const proof = await authenticate(salt);
    binding = {id:proof.id, salt, iv:randomBytes(12), revision:crypto.randomUUID()};
    binding.wrapped = await crypto.subtle.wrapKey('raw',key,proof.key,wrappingParams(header,binding));
  }
  await transaction(owner,'readwrite',(current,{vaults})=>{
    checkBinding(header,current,key);
    if (binding) current.passkey=binding;
    else delete current.passkey;
    vaults.put(current);
  });
}

export async function unlockHistoryKey(owner, authenticate) {
  const header = await getHeader(owner);
  const binding = header?.passkey;
  if (!binding?.id || !binding.revision || binding.salt?.byteLength!==32 ||
      binding.iv?.byteLength!==12 || binding.wrapped?.byteLength!==48) throw new VaultError('passkey');
  const proof = await authenticate(binding.salt,binding.id);
  if (binding.id!==proof.id) throw new VaultError('passkey');
  let key;
  try {
    key = await crypto.subtle.unwrapKey('raw',binding.wrapped,proof.key,wrappingParams(header,binding),
      'AES-GCM',false,['encrypt','decrypt']);
    if (await unseal(key,header)!==DATABASE) throw new VaultError('passkey');
  } catch {
    throw new VaultError('passkey');
  }
  checkBinding(header,await getHeader(owner),key);
  return session(header,key);
}

export async function unlockVault(owner, password, create = false) {
  const header = await getHeader(owner);
  if (create && header) throw new VaultError('exists');
  if (!create && !header) throw new VaultError('missing');
  if (typeof password !== 'string' || [...password.trim()].length < 10) {
    throw new VaultError(create ? 'weak' : 'password');
  }
  try {
    const salt = create ? randomBytes(16) : header.salt;
    const key = await deriveKey(password, salt);
    if (create) {
      const fresh = await newHeader(owner, key, salt);
      await transaction(owner, 'readwrite', (current, {vaults}) => {
        if (current) throw new VaultError('exists');
        vaults.add(fresh);
      });
      return session(fresh, key);
    }
    if (header.owner !== owner || await unseal(key, header) !== DATABASE) throw new VaultError('password');
    checkSession(header, await getHeader(owner), key);
    return session(header, key);
  } catch (error) {
    throw storageError(error);
  }
}

export async function deleteVault(owner) {
  await transaction(owner, 'readwrite', (_, {vaults, dialogs, chunks}) => {
    dialogs.delete(prefix(owner));
    chunks.delete(prefix(owner));
    vaults.delete(owner);
  });
}

function validFile(file) {
  return file && typeof file.name === 'string' && typeof file.type === 'string' &&
    Number.isSafeInteger(file.size) && file.size >= 0 && file.size <= FILE_LIMIT &&
    Number.isSafeInteger(file.lastModified);
}

function summary({id, version}, {messages, updated, files}) {
  const row = {id, version, updated, messages};
  if (files.length) row.fileNames = files.map(file => file.name);
  return row;
}

async function decodeDialog(key, header, row) {
  const text = await unseal(key, header, row);
  try {
    const {messages, updated, files = []} = JSON.parse(text);
    if (row.owner !== header.owner || !validId(row.id) || !Number.isSafeInteger(row.version) || row.version < 1 ||
      !Array.isArray(messages) || !Number.isSafeInteger(updated) || !Array.isArray(files) ||
      !files.every(file => validFile(file) && validId(file.fileId))) throw new VaultError('corrupt');
    return {messages, updated, files};
  } catch {
    throw new VaultError('corrupt');
  }
}

// Keep only encrypted Blob handles until the CAS transaction. An interrupted
// read, a version conflict or a quota failure cannot leave staged rows in IDB.
async function encryptFile(file, record, header, activeKey, pending) {
  const {name, type, size, lastModified} = file;
  const fileId = crypto.randomUUID();
  for (let index = 0; index * BLOCK < size; index++) {
    const start = index * BLOCK;
    const bytes = new Uint8Array(await file.slice(start, start + BLOCK).arrayBuffer());
    try {
      if (bytes.length !== Math.min(size - start, BLOCK)) throw new VaultError('invalid');
      const iv = randomBytes(12);
      const encrypted = await crypto.subtle.encrypt(params(header, iv, record, fileId, index), activeKey(), bytes);
      pending.push({owner:header.owner, id:record.id, fileId, index, iv, ciphertext:new Blob([encrypted])});
    } finally {
      bytes.fill(0);
    }
  }
  return {fileId, name, type, size, lastModified};
}

async function decryptFile(file, record, header, activeKey, chunks) {
  const {fileId, name, type, size, lastModified} = file;
  const parts = [];
  for (let index = 0; index * BLOCK < size; index++) {
    const chunk = chunks.get(fileId)?.get(index);
    const length = Math.min(BLOCK, size - index * BLOCK);
    if (!(chunk?.ciphertext instanceof Blob) || chunk.ciphertext.size !== length + 16) {
      throw new VaultError('corrupt');
    }
    const encrypted = await chunk.ciphertext.arrayBuffer();
    const key = activeKey();
    try {
      const plaintext = await crypto.subtle.decrypt(params(header, chunk.iv, record, fileId, index), key, encrypted);
      const bytes = new Uint8Array(plaintext);
      try {
        parts.push(new Blob([bytes]));
      } finally {
        bytes.fill(0);
      }
    } catch {
      throw new VaultError('corrupt');
    }
  }
  return new File(parts, name, {type, lastModified});
}

function session(header, key) {
  const {owner} = header;
  let references = new WeakMap();

  function activeKey(expected) {
    checkSession(expected, header, key);
    return key;
  }

  function remember(files, manifest, {id, version}) {
    files.forEach((file, index) => {
      if (!references.has(file)) references.set(file, new Map());
      references.get(file).set(id, {version, fileId:manifest[index].fileId});
    });
  }

  async function list({signal, onProgress} = {}) {
    signal?.throwIfAborted();
    const expected = header;
    const rows = await transaction(owner, 'readonly', (current, {dialogs, read}) => {
      checkSession(expected, current, key);
      read(dialogs.getAll(prefix(owner)), records => records);
    });
    const result = [];
    // Limit simultaneous plaintext buffers and yield between slow batches for painting.
    let lastYield = performance.now();
    for (let start = 0; start < rows.length; start += 4) {
      signal?.throwIfAborted();
      const batch = await Promise.all(rows.slice(start, start + 4).map(async row =>
        summary(row, await decodeDialog(activeKey(expected), expected, row))));
      signal?.throwIfAborted();
      checkSession(expected, header, key);
      result.push(...batch);
      onProgress?.(result.length, rows.length);
      if (result.length < rows.length && performance.now() - lastYield >= 16) {
        await new Promise(resolve => setTimeout(resolve, 0));
        lastYield = performance.now();
      }
    }
    signal?.throwIfAborted();
    checkSession(expected, header, key);
    return result.sort((a, b) => b.updated - a.updated);
  }

  function withDialog(expected, id, version, mode, action) {
    return transaction(owner, mode, (current, stores) => {
      checkSession(expected, current, key);
      stores.read(stores.dialogs.get([owner, id]), previous => {
        checkSession(expected, current, key);
        if ((previous ? previous.version : 0) !== version) throw new VaultError('conflict');
        return action(previous, stores);
      });
    });
  }

  async function loadFiles(id, version) {
    if (!validId(id) || !Number.isSafeInteger(version) || version <= 0) throw new VaultError('invalid');
    const expected = header;
    // IDB returns handles, not the contents of the encrypted Blobs. Read
    // one block at a time and never allocate a whole-file ArrayBuffer.
    const snapshot = await withDialog(expected, id, version, 'readonly', (row, {chunks, read}) => {
      read(chunks.getAll(prefix(owner, id)), blocks => ({row, blocks}));
    });
    const {row, blocks} = snapshot;
    const {files} = await decodeDialog(activeKey(expected), expected, row);
    const chunks = new Map(), restored = new Map();
    for (const block of blocks) {
      if (!chunks.has(block.fileId)) chunks.set(block.fileId, new Map());
      chunks.get(block.fileId).set(block.index, block);
    }
    try {
      for (const file of files) {
        if (!restored.has(file.fileId)) {
          restored.set(file.fileId, await decryptFile(file, row, expected, () => activeKey(expected), chunks));
        }
      }
      // Another tab might have removed or replaced the files during decryption.
      await withDialog(expected, id, version, 'readonly', () => {});
      checkSession(expected, header, key);
      const result = files.map(file => restored.get(file.fileId));
      remember(result, files, row);
      return result;
    } catch (error) {
      throw storageError(error);
    }
  }

  async function save({id, version, messages, files}) {
    const expected = header;
    checkSession(expected, header, key);
    if (!validId(id) || !Number.isSafeInteger(version) || version < 0 ||
      version === Number.MAX_SAFE_INTEGER || !Array.isArray(messages) ||
      (files !== undefined && !Array.isArray(files))) throw new VaultError('invalid');
    const sources = files?.slice();
    for (const file of sources || []) {
      if (file?.size > FILE_LIMIT) throw new VaultError('size');
      if (!(file instanceof Blob) || !validFile(file)) throw new VaultError('invalid');
    }
    let snapshot;
    try {
      snapshot = JSON.parse(JSON.stringify(messages));
    } catch {
      throw new VaultError('invalid');
    }
    const record = {owner, id, version:version + 1};
    try {
      const old = version ? await withDialog(expected, id, version, 'readonly', row => row) : null;
      const prior = old ? (await decodeDialog(activeKey(expected), expected, old)).files : [];
      const pending = [], selected = new Map();
      for (const file of sources || []) {
        if (selected.has(file)) continue;
        const cached = references.get(file)?.get(id);
        const previous = cached?.version === version && prior.find(item => item.fileId === cached.fileId);
        selected.set(file, previous || await encryptFile(file, record, expected, () => activeKey(expected), pending));
      }
      const manifest = sources ? sources.map(file => selected.get(file)) : prior;
      const retained = new Set(manifest.map(file => file.fileId));
      const payload = {updated:Date.now(), messages:snapshot, files:manifest};
      Object.assign(record, await seal(activeKey(expected), expected, JSON.stringify(payload), record));
      await withDialog(expected, id, version, 'readwrite', (_, {dialogs, chunks}) => {
        for (const {fileId} of prior) {
          if (!retained.has(fileId)) chunks.delete(prefix(owner, id, fileId));
        }
        for (const block of pending) chunks.add(block);
        dialogs.put(record);
      });
      checkSession(expected, header, key);
      if (sources) remember(sources, manifest, record);
      return summary(record, payload);
    } catch (error) {
      throw storageError(error);
    }
  }

  async function remove(id, version) {
    if (!validId(id) || !Number.isSafeInteger(version) || version <= 0) throw new VaultError('invalid');
    await withDialog(header, id, version, 'readwrite', (_, {dialogs, chunks}) => {
      chunks.delete(prefix(owner, id));
      dialogs.delete([owner, id]);
    });
  }

  async function clear() {
    const expected = header;
    checkSession(expected, header, key);
    try {
      // Rotate the authenticated generation without changing the password.
      // Pending saves and unlocked copies in other tabs cannot repopulate it.
      const fresh = await newHeader(owner, key, expected.salt);
      await transaction(owner, 'readwrite', (current, {vaults, dialogs, chunks}) => {
        checkSession(expected, current, key);
        dialogs.delete(prefix(owner));
        chunks.delete(prefix(owner));
        if (current.passkey) fresh.passkey=current.passkey;
        vaults.put(fresh);
      });
      header = fresh;
      references = new WeakMap();
    } catch (error) {
      throw storageError(error);
    }
  }

  return {list, save, loadFiles, remove, clear, lock() { key = null; references = new WeakMap(); }};
}
