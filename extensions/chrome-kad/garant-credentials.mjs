const encryption = {name: 'RSA-OAEP', hash: 'SHA-256'};
const bytes = value => new Uint8Array(Array.from(atob(value), char => char.charCodeAt(0)));
const base64 = value => btoa(String.fromCharCode(...new Uint8Array(value)));
let keysPromise;

async function loadKeys() {
  const db = await new Promise((resolve, reject) => {
    const request = indexedDB.open('aiagent-garant-login', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('keys');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    const saved = await new Promise((resolve, reject) => {
      const request = db.transaction('keys').objectStore('keys').get('login');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    if (saved) return saved;
    const keys = await crypto.subtle.generateKey({...encryption, modulusLength: 2048,
      publicExponent: new Uint8Array([1, 0, 1])}, false, ['encrypt', 'decrypt']);
    const record = {id: crypto.randomUUID(), publicKey: keys.publicKey, privateKey: keys.privateKey};
    await new Promise((resolve, reject) => {
      const tx = db.transaction('keys', 'readwrite');
      tx.oncomplete = resolve;
      tx.onabort = () => reject(tx.error);
      tx.objectStore('keys').put(record, 'login');
    });
    return record;
  } finally {db.close();}
}

function loginKeys() {
  keysPromise ||= loadKeys().catch(error => {
    keysPromise = undefined;
    throw error;
  });
  return keysPromise;
}

export async function loginPublicKey() {
  const record = await loginKeys();
  return {key_id: record.id, public_key: base64(await crypto.subtle.exportKey('spki', record.publicKey))};
}

export async function sealGarantLogin({key_id, public_key}, username, password) {
  const key = await crypto.subtle.importKey('spki', bytes(public_key), encryption, false, ['encrypt']);
  const secret = await crypto.subtle.generateKey({name: 'AES-GCM', length: 256}, true, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const text = new TextEncoder().encode(JSON.stringify({username, password}));
  const [wrappedKey, ciphertext] = await Promise.all([
    crypto.subtle.exportKey('raw', secret).then(raw => crypto.subtle.encrypt({name: 'RSA-OAEP'}, key, raw)),
    crypto.subtle.encrypt({name: 'AES-GCM', iv}, secret, text),
  ]);
  return {key_id, wrapped_key: base64(wrappedKey), iv: base64(iv), ciphertext: base64(ciphertext)};
}

export async function openGarantLogin(record) {
  if (!record) return null;
  const keys = await loginKeys();
  if (record.key_id !== keys.id) return null;
  const raw = await crypto.subtle.decrypt({name: 'RSA-OAEP'}, keys.privateKey, bytes(record.wrapped_key));
  const key = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
  const data = await crypto.subtle.decrypt({name: 'AES-GCM', iv: bytes(record.iv)}, key, bytes(record.ciphertext));
  const {username, password} = JSON.parse(new TextDecoder().decode(data));
  return typeof username === 'string' && username.length <= 100 && username.trim() &&
         typeof password === 'string' && password.length <= 512 && password ? {username, password} : null;
}
