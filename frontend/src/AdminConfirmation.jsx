import React, {useLayoutEffect, useRef} from 'react';
import {createRoot} from 'react-dom/client';
import {Fingerprint, ShieldCheck} from 'lucide-react';
import {browserSupportsWebAuthn, startAuthentication, WebAuthnAbortService} from '@simplewebauthn/browser';

function ConfirmationForm({dialog, username, label, retryKey, submit, cancel, busy, error}) {
  const password = useRef(null);
  useLayoutEffect(() => {
    if (!dialog.open) dialog.showModal();
    if (!busy) password.current.focus();
  }, [dialog, busy, error]);

  function confirm(event) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const proof = {password:password.current.value, code:form.elements.code.value.trim()};
    form.reset();
    submit(proof);
  }

  return <form className="admin-confirmation-form" onSubmit={confirm} aria-busy={busy}>
    <header><ShieldCheck size={21} aria-hidden="true"/><h2>Подтверждение администратора</h2></header>
    <strong>{label}</strong>
    <label>Логин администратора<input readOnly value={username} name="admin-login" autoComplete="section-admin username"/></label>
    <label>Ваш пароль<input ref={password} required disabled={busy} type="password" name="admin-password" autoComplete="section-admin current-password"/></label>
    <label>Код 2FA или резервный код<input required disabled={busy} name="code" autoComplete="one-time-code" spellCheck={false} autoCapitalize="none"/></label>
    {error && <p className="account-editor-error" role="alert">{error}</p>}
    {retryKey && <button className="admin-confirmation-key" type="button" disabled={busy}
      onClick={event => {event.currentTarget.form.reset(); submit();}}>
      <Fingerprint size={17} aria-hidden="true"/>Повторить с ключом доступа
    </button>}
    <footer>
      <button className="button secondary" type="button" onClick={cancel}>Отмена</button>
      <button className="button primary" disabled={busy}>{busy ? 'Проверяю…' : 'Подтвердить'}</button>
    </footer>
  </form>;
}

// The caller alone performs the mutation. A verification ticket authorizes just that request.
export async function confirmAdmin({options, username, label, binding}, verify, signal) {
  let dialog, root, cancel;
  let retryKey = Boolean(options && window.isSecureContext && browserSupportsWebAuthn());
  let busy = false, cancelled = false, keyPending = false;
  try {
    return await new Promise((resolve, reject) => {
      cancel = () => {
        cancelled = true;
        if (keyPending) WebAuthnAbortService.cancelCeremony();
        reject(new DOMException('Подтверждение отменено.', 'AbortError'));
      };
      if (signal?.aborted) return cancel();
      signal?.addEventListener('abort', cancel, {once:true});

      function show(error) {
        if (!dialog) {
          // A modal dialog joins the top layer even over an open account editor.
          dialog = document.createElement('dialog');
          dialog.className = 'admin-confirmation floating-tile';
          dialog.setAttribute('aria-label', 'Подтверждение администратора');
          dialog.oncancel = event => {event.preventDefault(); cancel();};
          document.body.append(dialog);
          root = createRoot(dialog);
        }
        root.render(<ConfirmationForm {...{dialog, username, label, retryKey, submit, cancel, busy, error}}/>);
      }

      async function submit(proof) {
        const byKey = !proof;
        if (busy || cancelled || (byKey && !retryKey)) return;
        busy = true;
        if (dialog) show();
        try {
          if (byKey) {
            keyPending = true;
            const credential = await startAuthentication({optionsJSON:options});
            keyPending = false;
            if (cancelled) return;
            proof = {credential};
          }
          // Once submitted, a challenge cannot be used a second time.
          retryKey = false;
          const result = await verify({binding, ...proof});
          if (!result?.ticket || typeof result.ticket !== 'string') throw Error('Подтверждение не получено.');
          resolve(result.ticket);
        } catch (error) {
          if (cancelled) return;
          if (error?.status === 401 || (!keyPending && error?.name === 'AbortError')) return reject(error);
          busy = keyPending = false;
          show(byKey ? 'Ключ доступа не подтверждён. Используйте пароль и код 2FA.'
            : error?.message || 'Не удалось подтвердить действие. Проверьте пароль и код 2FA.');
        }
      }
      if (retryKey) submit();
      else show();
    });
  } finally {
    signal?.removeEventListener('abort', cancel);
    dialog?.close();
    root?.unmount();
    dialog?.remove();
  }
}
