export function agentOption({name, id}) {
  return new Option(name === 'lawyer_rf' ? 'Юрист РФ' : name.replaceAll('_', ' '), id);
}

export function draftLink(link) {
  let expires;

  function clear() {
    window.clearTimeout(expires);
    link.hidden = true;
    link.removeAttribute('href');
  }

  function open(result) {
    clear();
    const id = result?.draft_id;
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) {
      throw new Error('Сервер не вернул ссылку на черновик. Повторите попытку.');
    }
    const url = new URL('/#draft=' + id, window.location.origin).href;
    // Office and browsers may silently block the window. Keep a user-activated link.
    link.href = url;
    link.hidden = false;
    expires = window.setTimeout(clear, result.expires_in * 1000);
    try {
      const ui = window.Office?.context?.ui;
      if (typeof ui?.openBrowserWindow === 'function') {
        ui.openBrowserWindow(url);
        return;
      }
    } catch { /* The host may not support openBrowserWindow. */ }
    try { window.open(url, '_blank', 'noopener,noreferrer'); }
    catch { /* The link remains available. */ }
  }

  return {clear, open};
}
