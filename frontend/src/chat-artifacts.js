const artifactSkills = new Set([
  'office_create', 'office_export_pdf', 'office_edit', 'office_redline', 'office_compare_redline', 'folder_review_report',
  'image_generate', 'presentation_create', 'google_drive_import', 'yandex_disk_import', 'mailru_cloud_import',
]);

export function artifactUrl(file) {
  if (!file || !/^[a-f0-9]{32}$/.test(file.id) || typeof file.name !== 'string') return '';
  return file.extension === 'png' ? '/api/images/' + file.id : '/api/files/' + file.id + '/download';
}

export function answerArtifacts(messages) {
  const answers = new Map();
  let pending = new Map();
  for (const [index, message] of messages.entries()) {
    if (message.role === 'user') pending = new Map();
    if (message.role === 'tool' && message.status === 'ok' && artifactSkills.has(message.skill)) {
      const file = message.output?.file;
      if (artifactUrl(file)) pending.set(file.id, file);
    }
    if (message.role === 'assistant' && message.messageId) {
      for (const file of message.files || []) {
        if (artifactUrl(file)) pending.set(file.id, file);
      }
      if (!pending.size) continue;
      answers.set(index, Array.from(pending.values()));
      pending = new Map();
    }
  }
  return answers;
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
