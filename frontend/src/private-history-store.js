// Only the owner, random ids and revision numbers are IndexedDB keys/metadata.
// Questions, answers, dates and generated presentations stay inside authenticated ciphertext.
const DATABASE = 'aiagent-private-history';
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
  corrupt: 'Не удалось проверить целостность приватной истории.',
  invalid: 'Недопустимые данные приватной истории.',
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
    const request = indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore('vaults', {keyPath:'owner'});
      request.result.createObjectStore('dialogs', {keyPath:['owner','id']});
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
      const tx = db.transaction(['vaults', 'dialogs'], mode);
      const vaults = tx.objectStore('vaults');
      const dialogs = tx.objectStore('dialogs');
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
      read(vaults.get(owner), header => action(header, {vaults, dialogs, read}));
    });
  } catch (error) {
    throw storageError(error);
  } finally {
    db?.close();
  }
}

// Compound string keys [owner, id] sort before the array sentinel [owner, []].
const ownerRange = owner => IDBKeyRange.bound([owner], [owner, []]);
const getHeader = owner => transaction(owner, 'readonly', header => header);
const randomBytes = size => crypto.getRandomValues(new Uint8Array(size));

async function deriveKey(password, salt) {
  const bytes = encoder.encode(password);
  try {
    const material = await crypto.subtle.importKey('raw', bytes, 'PBKDF2', false, ['deriveKey']);
    return await crypto.subtle.deriveKey(
      {name:'PBKDF2', salt, iterations:600_000, hash:'SHA-256'}, material,
      {name:'AES-GCM', length:256}, false, ['encrypt','decrypt'],
    );
  } finally {
    bytes.fill(0);
  }
}

function params({owner, generation}, iv, record) {
  const purpose = record ? ['dialog', record.id, record.version] : ['verifier'];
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
  await transaction(owner, 'readwrite', (_, {vaults, dialogs}) => {
    dialogs.delete(ownerRange(owner));
    vaults.delete(owner);
  });
}

function session(header, key) {
  const {owner} = header;

  async function list() {
    const expected = header;
    const rows = await transaction(owner, 'readonly', (current, {dialogs, read}) => {
      checkSession(expected, current, key);
      read(dialogs.getAll(ownerRange(owner)), records => records);
    });
    const result = [];
    for (const row of rows) {
      checkSession(expected, header, key);
      const {id, version} = row;
      const text = await unseal(key, expected, row);
      try {
        const {messages, updated} = JSON.parse(text);
        if (row.owner !== owner || !validId(id) || !Number.isSafeInteger(version) || version < 1 ||
          !Array.isArray(messages) || !Number.isSafeInteger(updated)) throw new VaultError('corrupt');
        result.push({id, version, updated, messages});
      } catch {
        throw new VaultError('corrupt');
      }
    }
    checkSession(expected, header, key);
    return result.sort((a, b) => b.updated - a.updated);
  }

  function change(expected, id, version, record) {
    return transaction(owner, 'readwrite', (current, {dialogs, read}) => {
      checkSession(expected, current, key);
      read(dialogs.get([owner, id]), previous => {
        checkSession(expected, current, key);
        if ((previous ? previous.version : 0) !== version) throw new VaultError('conflict');
        if (record) dialogs.put(record);
        else dialogs.delete([owner, id]);
      });
    });
  }

  async function save({id, version, messages}) {
    const expected = header;
    checkSession(expected, header, key);
    if (!validId(id) || !Number.isSafeInteger(version) || version < 0 ||
      version === Number.MAX_SAFE_INTEGER || !Array.isArray(messages)) throw new VaultError('invalid');
    let text;
    try {
      text = JSON.stringify({updated:Date.now(), messages});
    } catch {
      throw new VaultError('invalid');
    }
    const record = {owner, id, version:version + 1};
    try {
      Object.assign(record, await seal(key, expected, text, record));
      await change(expected, id, version, record);
      checkSession(expected, header, key);
      return {id, version:record.version, ...JSON.parse(text)};
    } catch (error) {
      throw storageError(error);
    }
  }

  async function remove(id, version) {
    if (!validId(id) || !Number.isSafeInteger(version) || version <= 0) throw new VaultError('invalid');
    await change(header, id, version);
  }

  async function clear() {
    const expected = header;
    checkSession(expected, header, key);
    try {
      // Rotate the authenticated generation without changing the password.
      // Pending saves and unlocked copies in other tabs cannot repopulate it.
      const fresh = await newHeader(owner, key, expected.salt);
      await transaction(owner, 'readwrite', (current, {vaults, dialogs}) => {
        checkSession(expected, current, key);
        dialogs.delete(ownerRange(owner));
        vaults.put(fresh);
      });
      header = fresh;
    } catch (error) {
      throw storageError(error);
    }
  }

  return {list, save, remove, clear, lock() { key = null; }};
}
