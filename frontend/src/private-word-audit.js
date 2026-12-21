// A random reference links events for one copy, never derived from its contents.
export const newWordRef = () => crypto.randomUUID().replaceAll('-', '').slice(0, 12);

export function wordReporter(api, document, ref = newWordRef()) {
  let pending = Promise.resolve();
  function report(stage, applied, skipped) {
    if (!api) return;
    const body = JSON.stringify({ref, document, stage, applied, skipped});
    // Preserve ordering without holding up generation or requiring the network to save.
    pending = pending.then(() => api('/privacy/word-events', {
      method:'POST', body, keepalive:true, cache:'no-store', signal:AbortSignal.timeout?.(8000),
    })).catch(() => {});
    return pending;
  }
  return {ref, report};
}

export async function savePrivateWord(file, report) {
  // Only a completed write confirms saving. A regular download has no completion API.
  if (typeof window.showSaveFilePicker === 'function' && window.isSecureContext) {
    let handle;
    try {
      handle = await window.showSaveFilePicker({
        suggestedName:file.name,
        types:[{description:'Word', accept:{'application/vnd.openxmlformats-officedocument.wordprocessingml.document':['.docx']}}],
      });
      const stream = await handle.createWritable();
      try {
        await stream.write(file);
        await stream.close();
      } catch (error) {
        await stream.abort().catch(() => {});
        throw error;
      }
      report('saved');
      return 'saved';
    } catch (error) {
      if (!handle && error.name === 'AbortError') {
        report('download_cancelled');
        return 'cancelled';
      }
      // The picker can be unavailable in an embedded web view.
      if (handle || !['SecurityError','NotSupportedError'].includes(error.name)) {
        report('download_error');
        return 'error';
      }
    }
  }
  try {
    const link = document.createElement('a');
    const url = URL.createObjectURL(file);
    link.href = url;
    link.download = file.name;
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    link.click();
    report('download_started');
    return 'started';
  } catch {
    report('download_error');
    return 'error';
  }
}
