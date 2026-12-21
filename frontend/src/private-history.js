const pptx = 'application/vnd.openxmlformats-officedocument.presentationml.presentation';

export function historyOwner({current_user: user}) {
  if (user === null) return 'local';
  return user?.id != null && String(user.id) ? 'user-' + user.id : null;
}

async function encodeDeck({file, count}) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 8192) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return {count, data:btoa(binary)};
}

// A normal thread may contain private turns. Persist only finished pairs,
// keeping the original files in separate encrypted blocks, outside messages.
export async function packPrivate(messages, files) {
  const rows = [];
  for (let i = 1; i < messages.length; i++) {
    const question = messages[i-1], answer = messages[i];
    if (question.private !== true || answer.private !== true ||
        question.role !== 'user' || answer.role !== 'assistant' ||
        typeof question.privateQuestion !== 'string' || typeof answer.text !== 'string' ||
        answer.loading || answer.error) continue;
    const output = {role:'assistant', text:answer.text};
    if (typeof answer.speaker === 'string') output.speaker = answer.speaker;
    // Keep reviewed copies in the encrypted file store, not in the message JSON.
    if (answer.review?.file instanceof Blob) {
      output.review={index:files.length,count:answer.review.count,ref:answer.review.ref};
      files.push(answer.review.file);
    }
    if (answer.deck?.file instanceof Blob) output.deck = await encodeDeck(answer.deck);
    rows.push({role:'user', text:question.privateQuestion, ...(question.localOnly ? {localOnly:true} : {})}, output);
  }
  return rows;
}

export function unpackPrivate(rows, files=[]) {
  const invalid = () => { throw Error('Не удалось прочитать сохранённый диалог.'); };
  if (!Array.isArray(rows) || !rows.length || rows.length % 2) invalid();
  return rows.map((row, i) => {
    const role = i % 2 ? 'assistant' : 'user';
    if (row?.role !== role || typeof row.text !== 'string') invalid();
    const message = {role, text:row.text, id:crypto.randomUUID(), private:true};
    if (role === 'user') return {...message, privateQuestion:row.text, localOnly:row.localOnly === true};
    message.unusedValues = [];
    if (typeof row.speaker === 'string') message.speaker = row.speaker;
    if (row.review) {
      const {index,count,ref}=row.review;
      if(ref !== undefined && (typeof ref !== 'string'||!/^[a-f0-9]{12}$/.test(ref)))invalid();
      if(!Number.isSafeInteger(index)||!Number.isSafeInteger(count)||count<1||!(files[index] instanceof Blob))invalid();
      message.review={file:files[index],count,ref};
    }
    if (row.deck) {
      const {count, data} = row.deck;
      if (!Number.isSafeInteger(count) || count < 1 || typeof data !== 'string') invalid();
      const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
      message.deck = {count, file:new Blob([bytes], {type:pptx})};
    }
    return message;
  });
}
