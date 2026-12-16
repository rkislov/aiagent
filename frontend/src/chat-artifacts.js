const artifactSkills = new Set([
  'office_create', 'office_export_pdf', 'office_edit', 'office_redline', 'office_compare_redline', 'folder_review_report',
  'image_generate', 'presentation_create', 'google_drive_import', 'yandex_disk_import', 'mailru_cloud_import',
]);

export function artifactUrl(file) {
  if (!file || !/^[a-f0-9]{32}$/.test(file.id) || typeof file.name !== 'string') return '';
  return file.extension === 'png' ? '/api/images/' + file.id : '/api/files/' + file.id + '/download';
}

export function answerArtifacts(messages) {
  const filesByAnswer = new Map();
  const movedToAnswer = new Set();
  let toolRows = [];
  const pending = new Map();
  for (const [index, message] of messages.entries()) {
    if (message.role === 'user') {
      pending.clear();
      toolRows = [];
    }
    if (message.role === 'tool' && message.status === 'ok' && artifactSkills.has(message.skill)) {
      const file = message.output?.file;
      if (artifactUrl(file)) {
        pending.set(file.id, file);
        toolRows.push(index);
      }
    }
    if (message.role === 'assistant' && message.messageId) {
      for (const file of message.files || []) {
        if (artifactUrl(file)) pending.set(file.id, file);
      }
      if (!pending.size) continue;
      filesByAnswer.set(index, Array.from(pending.values()));
      // Until an answer is saved, the tool result is the only download available.
      for (const row of toolRows) movedToAnswer.add(row);
      toolRows = [];
      pending.clear();
    }
  }
  return {filesByAnswer, movedToAnswer};
}

export function resolveSandboxLink(url, files) {
  let filename;
  try {
    filename = decodeURIComponent(url.slice(url.lastIndexOf('/') + 1)).normalize('NFC');
  } catch {
    return '';
  }
  const matches = files.filter(file => file.name.normalize('NFC') === filename);
  return matches.length === 1 ? artifactUrl(matches[0]) : '';
}

// Build a draft only. The caller adds the existing file to the visible attachments.
export function quoteResult(draft, text, file, page) {
  const source = file?.extension === 'pdf' ? ' на странице ' + page : '';
  const format = file?.extension === 'docx' ? ' Верни копию DOCX с исправлениями Word.' : '';
  const quote = text.split(/\r\n?|\n/).map(line => '> ' + line).join('\n');
  const prompt = 'Измени только выделенный фрагмент' + source + '.' + format + '\n\n' + quote + '\n\nЧто изменить: ';
  return draft ? draft + '\n\n' + prompt : prompt;
}
