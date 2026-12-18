import {activeLibraryFiles, fileDigest, fileFormat, fileKey, isImageFile, isPrivateFormat, libraryIndex, PRIVATE_FILE_HINT, PRIVATE_FILE_LIMIT_MIB, uploadOfficeFile} from './officeUpload.js';

// Keep repository questions in the chat unless the user asks for an export.
export function defaultWordReport(files) {
  return files.some(file=>fileFormat(file)!=='md') && !files.some(file=>fileFormat(file)==='pptx');
}

export function mergeAttachments(current, incoming) {
  const keys = new Set(current.map(fileKey)), ids = new Set(current.map(f=>f.id));
  const result = [...current];
  for (const file of incoming) {
    const key = fileKey(file);
    if (ids.has(file.id) || keys.has(key)) continue;
    keys.add(key);
    ids.add(file.id);
    result.push(file);
  }
  return result.length===current.length ? current : result;
}

// In private mode even a photo is a local text source, never a vision attachment.
export function splitAttachments(attachments, privateMode) {
  const files = [], images = [];
  for (const file of attachments) {
    if (!privateMode && isImageFile(file)) images.push(file);
    else files.push(file);
  }
  return {files, images};
}

// This is the only path that publishes documents and photos selected in the composer.
// Refresh before sending in case another tab uploaded the same files meanwhile.
export async function publishDocuments(files, team, signal, progress) {
  const index = await libraryIndex(signal);
  const documents = [];
  for (const [i,file] of files.entries()) {
    signal.throwIfAborted();
    progress?.(i+1, files.length);
    const saved = file.pending ? await uploadOfficeFile(file.device, signal, index, file.sha256) : file;
    documents.push(saved);
    if (team?.contract_file_id === file.id) team = {...team, contract_file_id:saved.id};
  }
  return {...splitAttachments(mergeAttachments([],documents), false), team};
}

export const privateCompatible = file => isPrivateFormat(file) && Number.isSafeInteger(file.size)
  && file.size>0 && file.size<=PRIVATE_FILE_LIMIT_MIB*1024*1024 && (!file.generated || /\.png$/i.test(file.name));

async function libraryBlob(file, signal, generatedHashes) {
  signal?.throwIfAborted();
  const path = file.generated ? '/api/images/'+file.id : '/api/files/'+file.id+'/download';
  const response = await fetch(path, {signal,cache:'no-store',redirect:'error'});
  if (!response.ok) throw Error('Не удалось открыть документ из библиотеки. Выберите его заново.');
  const blob = await response.blob();
  const hash = blob.size===file.size && await fileDigest(blob,signal);
  const expected = file.sha256 || generatedHashes?.get(file.id);
  if (!hash || (expected && hash!==expected))
    throw Error('Файл в библиотеке изменился. Анализ не запущен. Выберите файл заново.');
  if (file.generated) generatedHashes?.set(file.id,hash);
  return blob;
}

// A device selection is already byte-identical to the matched library item.
// Only an explicit library selection needs to download a copy. Fetch lazily
// so large selections don't retain all uncompressed documents at once.
export function privateDocument(file, signal, generatedHashes) {
  if (file.device && privateCompatible(file.device)) return file.device;
  if (file.device || !privateCompatible(file) || !/^[a-f0-9]{32}$/.test(file.id) || (!file.generated && !file.sha256)) {
    throw Error('Для приватного запроса выберите ' + PRIVATE_FILE_HINT + '.');
  }
  // Give streaming readers the verified Blob itself. Only binary readers
  // need a contiguous buffer. Neither is retained in the pinned selection.
  const getBlob = (readSignal=signal) => libraryBlob(file,readSignal,generatedHashes);
  return {
    name:file.name, size:file.size, getBlob,
    async arrayBuffer() {return (await getBlob()).arrayBuffer();},
  };
}

// This object is owned by one immutable selection in one private chat.
// Retain extracted text only, not server downloads, questions or answers.
export function privateSelection(attachments) {
  const indexed = file=>!file.device&&!file.generated;
  const hasLibrary = attachments.some(indexed);
  const generatedHashes = new Map();
  let files = attachments;
  return {
    parts:undefined,
    annotations:undefined,
    async open(signal) {
      if (hasLibrary && (this.parts || files.some(file=>indexed(file)&&!file.sha256))) {
        const current = new Map((await activeLibraryFiles(signal)).map(row=>[row.id,row]));
        files = files.map(file=>{
          if(!indexed(file))return file;
          const row = current.get(file.id);
          if(!row || (file.sha256 && fileKey(row)!==fileKey(file))) {
            this.parts = this.annotations = undefined;
            throw Error('Документ больше недоступен в библиотеке. Уберите его или выберите заново.');
          }
          return row;
        });
      }
      signal.throwIfAborted();
      const sources = files.map(file=>privateDocument(file,signal,generatedHashes));
      // Generated PNGs are outside the upload index. Check access and bytes
      // against their first download before using cached text on a later turn.
      if (this.parts) {
        try {
          for (const file of files) {
            if (!file.device && file.generated) await libraryBlob(file,signal,generatedHashes);
          }
        } catch (error) {
          this.parts = this.annotations = undefined;
          throw error;
        }
      }
      return sources;
    },
  };
}
