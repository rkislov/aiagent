import {sha256} from "@noble/hashes/sha2";
import {bytesToHex} from "@noble/hashes/utils";

export const OFFICE_FILE_LIMIT_MIB = 200;
const textFormats = '.txt,.md,.markdown';
export const PRIVATE_FILE_ACCEPT = textFormats + ',.docx';
export const PRIVATE_FILE_LABEL = 'TXT, MD или DOCX';
export const PRIVATE_FILE_LIMIT_MIB = 30;
export const PRIVATE_FILE_HINT = `${PRIVATE_FILE_LABEL} до ${PRIVATE_FILE_LIMIT_MIB} МиБ`;
export const OFFICE_FILE_ACCEPT = '.doc,.docx,.dot,.dotx,.rtf,.xls,.xlsx,.xlsb,.xlt,.xltx,.ppt,.pptx,.pps,.ppsx,.pot,.potx,.odt,.ott,.fodt,.ods,.ots,.fods,.odp,.otp,.fodp,.csv,.tsv,.pdf,' + textFormats;
export const IMAGE_FILE_ACCEPT = '.heic,.heif,.jpeg,.jpg,.png,.webp';
export const WORKSPACE_FILE_ACCEPT = OFFICE_FILE_ACCEPT + ',' + IMAGE_FILE_ACCEPT;

const workspaceExtensions = new Set(WORKSPACE_FILE_ACCEPT.split(','));
const imageExtensions = new Set(IMAGE_FILE_ACCEPT.split(','));
const privateExtensions = new Set(PRIVATE_FILE_ACCEPT.split(','));
const suffix = name => name?.match(/\.[^.]+$/)?.[0].toLowerCase();
export const isPrivateFormat = file => privateExtensions.has(suffix(file?.name));

export function fileFormat(file) {
  const ext = (file.extension || suffix(file.name)?.slice(1) || '').toLowerCase();
  return ext === 'markdown' ? 'md' : ext === 'jpeg' ? 'jpg' : ext;
}

export function isImageFile(file) {
  const extension = file.extension || file.name.match(/\.([^.]+)$/)?.[1];
  return !!extension && imageExtensions.has('.' + extension.toLowerCase());
}

export const imagePreviewUrl = file => file.generated ? '/api/images/'+encodeURIComponent(file.id) : '/api/files/' + encodeURIComponent(file.id) + '/preview';

export function validateOfficeFile(file) {
  if (!file?.size || !workspaceExtensions.has(suffix(file.name))) {
    throw new Error('Выберите непустой документ Office, PDF, TXT, Markdown или изображение HEIC, HEIF, JPEG, PNG или WebP.');
  }
  if (file.size > OFFICE_FILE_LIMIT_MIB * 1024 * 1024) {
    throw new Error(`Файл больше ${OFFICE_FILE_LIMIT_MIB} МиБ. Разделите документ или уменьшите размер вложенных изображений.`);
  }
}

// Hash in small slices so a large selection never needs a second copy in memory.
export async function fileDigest(file, signal) {
  const hash = sha256.create(), block = 1024 * 1024;
  for (let offset=0; offset<file.size; offset+=block) {
    signal?.throwIfAborted();
    hash.update(new Uint8Array(await file.slice(offset, offset+block).arrayBuffer()));
  }
  signal?.throwIfAborted();
  return bytesToHex(hash.digest());
}

export function fileKey(file) {
  // Identical bytes can have different readers (for example TXT and CSV).
  return file.sha256 ? [fileFormat(file), file.size, file.sha256].join(':') : file.id;
}

// Keep this snapshot scoped to one selection or send. In particular, never
// transmit names, sizes or hashes of local private documents for a lookup.
export async function activeLibraryFiles(signal) {
  const response = await fetch('/api/file-library/fingerprints', {signal,cache:'no-store',redirect:'error'});
  if (!response.ok) throw Error('Не удалось сверить файлы с библиотекой. Повторите попытку.');
  return response.json();
}

export async function libraryIndex(signal) {
  const index = new Map();
  for (const row of await activeLibraryFiles(signal)) {
    const key = fileKey(row);
    if (!index.has(key)) index.set(key, {...row, url:'/api/files/'+row.id+'/download'});
  }
  return index;
}

export async function stageFile(file, index, signal) {
  validateOfficeFile(file);
  const sha256 = await fileDigest(file, signal);
  const row = {name:file.name, size:file.size, sha256};
  const match = index.get(fileKey(row));
  return match ? {...match, reused:true, device:file} : {...row, id:crypto.randomUUID(), device:file, pending:true};
}

export async function uploadOfficeFile(file, signal, index, digest) {
  validateOfficeFile(file);
  index ??= await libraryIndex(signal);
  const key = fileKey({name:file.name, size:file.size, sha256:digest || await fileDigest(file, signal)});
  signal?.throwIfAborted();
  if (index.has(key)) return {...index.get(key), reused:true};
  const response = await fetch('/api/files', {
    method: 'POST', redirect:'error',
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-Office-Filename': encodeURIComponent(file.name),
    },
    body: file,
    signal,
  });
  if (response.ok) {
    const saved = await response.json();
    if (fileKey(saved) !== key) throw Error('Содержимое файла изменилось. Выберите его заново.');
    index.set(key, saved);
    return saved;
  }
  const data = await response.json().catch(() => null);
  if (typeof data?.detail === 'string') throw new Error(data.detail);
  if (response.status === 413) throw new Error('Сервер отклонил размер файла. Выберите файл меньшего размера.');
  throw new Error('Не удалось загрузить файл (HTTP '+response.status+').');
}
