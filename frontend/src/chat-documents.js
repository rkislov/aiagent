import {activeLibraryFiles, fileDigest, fileFormat, fileKey, isPrivateFormat, libraryIndex, PRIVATE_FILE_HINT, PRIVATE_FILE_LIMIT_MIB, uploadOfficeFile} from './officeUpload.js';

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

// This is the only path that publishes documents selected in the composer.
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
  return {files:mergeAttachments([],documents), team};
}

export const privateCompatible = file => isPrivateFormat(file) && file.size <= PRIVATE_FILE_LIMIT_MIB*1024*1024;

// A device selection is already byte-identical to the matched library item.
// Only an explicit library selection needs to download a copy. Fetch lazily
// so large selections don't retain all uncompressed documents at once.
export function privateDocument(file, signal) {
  if (file.device) return file.device;
  if (!privateCompatible(file) || !/^[a-f0-9]{32}$/.test(file.id) || !file.sha256) {
    throw Error('Для приватного запроса выберите ' + PRIVATE_FILE_HINT + '.');
  }
  return {
    name:file.name, size:file.size,
    async arrayBuffer() {
      const response = await fetch('/api/files/'+file.id+'/download', {signal,cache:'no-store',redirect:'error'});
      if (!response.ok) throw Error('Не удалось открыть документ из библиотеки. Выберите его заново.');
      const blob = await response.blob();
      if (blob.size!==file.size || await fileDigest(blob,signal)!==file.sha256)
        throw Error('Файл в библиотеке изменился. Анализ не запущен. Выберите файл заново.');
      return blob.arrayBuffer();
    },
  };
}

// This object is owned by one immutable selection in one private chat.
// Retain extracted text only, not server downloads, questions or answers.
export function privateSelection(attachments) {
  const library = attachments.filter(file=>!file.device);
  let files = attachments;
  return {
    parts:undefined,
    annotations:undefined,
    async open(signal) {
      if (library.length && (this.parts || files.some(file=>!file.device&&!file.sha256))) {
        const current = new Map((await activeLibraryFiles(signal)).map(row=>[row.id,row]));
        files = files.map(file=>{
          if(file.device)return file;
          const row = current.get(file.id);
          if(!row || (file.sha256 && fileKey(row)!==fileKey(file))) {
            this.parts = this.annotations = undefined;
            throw Error('Документ больше недоступен в библиотеке. Уберите его или выберите заново.');
          }
          return row;
        });
      }
      signal.throwIfAborted();
      return files.map(file=>privateDocument(file,signal));
    },
  };
}
