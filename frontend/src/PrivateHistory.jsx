import {HistoryProgress} from './HistoryProgress';
import React, {useEffect, useRef, useState} from 'react';
import {Fingerprint, History, Loader2, LockKeyhole, LockKeyholeOpen, MessageSquare, Paperclip, Search, Trash2, X} from 'lucide-react';
import {deleteVault, historyAccess, unlockVault, configureHistoryKey, unlockHistoryKey} from './private-history-store.js';

import {historyKey} from './history-passkey.js';

const date = new Intl.DateTimeFormat('ru-RU', {dateStyle:'medium', timeStyle:'short'});
const fold = text => text.normalize('NFC').toLowerCase().replaceAll('ё', 'е').replace(/\s+/g, ' ').trim();
function title(row) {
  const question = row.messages.find(item => item.role === 'user' && item.text?.trim())?.text.trim();
  if (!question) return 'Приватный диалог';
  return question.length > 150 ? question.slice(0, 149) + '…' : question;
}
const details = 'Браузер зашифрует и сохранит вопросы, ответы, исходные файлы, копии Word с правками и готовые PPTX. При открытии чата исходные файлы прикрепятся снова. Их копии хранятся независимо от библиотеки и удаляются вместе с диалогом. Таблицы замен не сохраняются. История не передаётся модели автоматически.';
const reminder = 'После обновления вкладки историю понадобится разблокировать снова. Сохраните фразу на случай потери ключа. Очистка данных сайта удалит историю.';

function Confirmation({request, busy, cancel, accept}) {
  const reset = request.kind === 'reset', one = request.kind === 'one';
  return <section className="private-history-confirm">
    <h3>{reset ? 'Сбросить хранилище?' : one ? 'Удалить диалог?' : 'Удалить всю приватную историю?'}</h3>
    {one && <strong>{title(request.row)}</strong>}
    <p>{one && !request.row.fileNames?.length ? 'Диалог и сохранённые в нём презентации будут удалены безвозвратно.'
      : (one ? 'Диалог' : 'Все ваши приватные диалоги') + ', локальные копии исходных файлов и готовые презентации будут удалены из этого браузера безвозвратно. Файлы в библиотеке останутся.'}
      {reset && ' После этого можно будет создать новую парольную фразу.'}</p>
    <div className="private-history-actions">
      <button type="button" className="private-history-secondary" autoFocus disabled={busy} onClick={cancel}>Отмена</button>
      <button type="button" className="private-history-danger" disabled={busy} onClick={accept}>
        <Trash2 size={16}/>{reset ? 'Сбросить и удалить всё' : one ? 'Удалить диалог' : 'Удалить всё'}
      </button>
    </div>
  </section>;
}

function Access({create, hasCurrent, busy, submit, reset, linked, canUseKey, unlockKey}) {
  const withKey = !create && linked && canUseKey;
  return <>
    <p className="private-history-lead">{hasCurrent
      ? 'Сохраним уже видимую приватную переписку с вложениями и следующие приватные диалоги в этой вкладке.'
      : 'Включите сохранение приватных диалогов в этой вкладке.'}</p>
    {withKey ? <>
      <button type="button" className="private-history-primary" autoFocus disabled={busy} onClick={unlockKey}>
        <Fingerprint size={19}/>Разблокировать по Passkey
      </button>
      <p>Подтвердите доступ на устройстве или введите парольную фразу ниже.</p>
    </> : <p>{details}</p>}
    <form className="private-history-form" autoComplete="off" onSubmit={submit}>
      <label>{create ? 'Создайте отдельную парольную фразу' : 'Парольная фраза истории'}
        <input type="password" autoComplete={create ? 'new-password' : 'off'} required autoFocus={!withKey}
          placeholder={create ? 'Не менее 10 символов' : 'Введите фразу'} disabled={busy}/>
      </label>
      {create && <label>Повторите парольную фразу
        <input type="password" autoComplete="new-password" required disabled={busy}/>
      </label>}
      {canUseKey && !linked && <label className="history-enable-key">
        <input type="checkbox" name="enableKey" disabled={busy}/>Подключить Passkey для следующих открытий
      </label>}
      {canUseKey && !linked && <p>Понадобится ключ из раздела «Профиль → Ключи доступа» с поддержкой PRF.</p>}
      <p>{create && 'Восстановить фразу нельзя. '}{reminder}</p>
      <button type="submit" className={withKey?'private-history-secondary':'private-history-primary'} disabled={busy}>
        <LockKeyholeOpen size={16}/>{create ? 'Включить историю' : 'Открыть историю'}
      </button>
    </form>
    {!create && <button type="button" className="private-history-forgot" disabled={busy} onClick={reset}>Не помню фразу</button>}
  </>;
}

function Conversations({rows, query, setQuery, currentId, busy, openingId, open, remove}) {
  const term = fold(query);
  const match = text => text && fold(text).includes(term);
  const matches = term ? rows.filter(row => row.fileNames?.some(match) || row.messages.some(item => match(item.text))) : rows;
  return <>
    <label className="private-history-search">
      <Search size={16}/>
      <input type="search" autoComplete="off" autoCorrect="off" spellCheck={false} aria-label="Поиск по приватной истории"
        placeholder="Поиск по тексту и именам файлов" disabled={busy} value={query} onChange={event => setQuery(event.target.value)}/>
    </label>
    {!matches.length ? <p className="private-history-empty" role="status">{term ? 'Совпадений нет.' : 'Здесь появятся ваши приватные диалоги.'}</p> :
      <ul className="private-history-list">
        {matches.map(row => {
          const current = row.id === currentId, question = title(row), opening = row.id === openingId;
          const names = row.fileNames || [];
          return <li key={row.id} aria-current={current || undefined}>
            <button type="button" className="private-history-item" disabled={busy} aria-busy={opening} onClick={() => open(row)}>
              {opening ? <Loader2 className="private-history-spinner" size={17}/> : <MessageSquare size={17}/>}
              <span>
                <strong>{question}</strong>
                {opening ? <small role="status">{names.length ? 'Расшифровываем и прикрепляем файлы…' : 'Открываем диалог…'}</small> :
                  !!names.length && <small className="private-history-files" title={names.join('\n')}>
                    <Paperclip size={13}/><span>{names.find(match) || names[0]}</span>
                    {names.length > 1 && <b>+{names.length - 1}</b>}
                  </small>}
                <small><time dateTime={new Date(row.updated).toISOString()}>{date.format(row.updated)}</time>{current && <b>Текущий</b>}</small>
              </span>
            </button>
            <button type="button" className="private-history-icon" disabled={busy} title="Удалить диалог"
              aria-label={'Удалить диалог «' + question + '»'} onClick={() => remove(row)}><Trash2 size={16}/></button>
          </li>;
        })}
      </ul>}
  </>;
}

function HistoryDialog({api, owner, vault, currentId, onUnlock, onLock, onOpen, onDelete, onClose, hasCurrent}) {
  const dialog = useRef(null);
  const [exists, setExists] = useState(null);
  const [linked, setLinked] = useState(false);
  const [notice, setNotice] = useState('');
  const canUseKey = owner!=='local' && window.isSecureContext && !!window.PublicKeyCredential;
  const authenticate = (salt,id) => historyKey(api,owner,salt,id);
  const [progress, setProgress] = useState(null);
  const [rows, setRows] = useState(null);
  const [query, setQuery] = useState('');
  const [request, setRequest] = useState(null);
  const [pending, setPending] = useState(null);
  const busy = Boolean(pending);
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setProgress(null);
    setRows(null);
    setExists(null);
    Promise.all([historyAccess(owner),vault?.list({signal, onProgress:(done, total) => setProgress({done, total})})]).then(([access,result]) => {
      if (signal.aborted) return;
      if (vault) setRows(result);
      setExists(access.exists);
      setLinked(access.linked);
    }).catch(failure => {
      if (!signal.aborted) setError(failure.message || 'Не удалось прочитать историю в этом браузере.');
    });
    return () => controller.abort();
  }, [owner, vault, revision]);

  async function run(task, openingId, label) {
    if (busy) return;
    setPending({openingId, label});
    setNotice('');
    setError('');
    try { await task(); }
    catch (failure) {
      setError(failure.message || 'Не удалось открыть приватную историю.');
      if (['exists','missing','conflict','stale'].includes(failure.code)) {
        setRequest(null);
        refresh(value => value + 1);
      }
    } finally {setPending(null);}
  }

  function submit(event) {
    event.preventDefault();
    const [password, repeat] = event.currentTarget.elements;
    const phrase = password.value;
    if (!exists && Array.from(phrase.trim()).length < 10) {
      setError('Используйте не менее 10 символов.');
      return password.focus();
    }
    if (!exists && phrase !== repeat.value) {
      setError('Парольные фразы не совпадают.');
      return repeat.select();
    }
    const enable = event.currentTarget.elements.namedItem('enableKey')?.checked;
    event.currentTarget.reset();
    run(async () => {
      const unlocked = await unlockVault(owner, phrase, !exists);
      if (!dialog.current) return unlocked.lock?.();
      if (enable) {
        try {
          await configureHistoryKey(owner,phrase,authenticate);
          setLinked(true);
          setNotice('Passkey подключён для этого браузера.');
        } catch (failure) {
          setError('История открыта по фразе. Passkey не подключён. '+failure.message);
        }
      }
      if (!dialog.current) return unlocked.lock();
      await onUnlock(unlocked, !exists && !enable);
    }, null, enable ? 'Подключаю Passkey…' : exists ? 'Разблокирую историю…' : 'Создаю хранилище…');
  }

  function unlockKey() {
    run(async () => {
      const unlocked = await unlockHistoryKey(owner,authenticate);
      if (!dialog.current) return unlocked.lock();
      await onUnlock(unlocked,false);
    }, null, 'Жду подтверждения Passkey…');
  }

  function manageKey(event) {
    event.preventDefault();
    const phrase = event.currentTarget.elements.namedItem('phrase').value;
    event.currentTarget.reset();
    run(async () => {
      await configureHistoryKey(owner,phrase,linked ? null : authenticate);
      setLinked(!linked);
      setNotice(linked ? 'Passkey отключён для этой истории.' : 'Passkey подключён для этого браузера.');
    }, null, linked ? 'Отключаю Passkey…' : 'Подключаю Passkey…');
  }

  function confirm(next) {
    setError('');
    setRequest(next);
  }

  function remove() {
    run(async () => {
      if (request.kind === 'reset') {
        await deleteVault(owner);
        setExists(false);
        setLinked(false);
      } else {
        const row = request.row;
        if (row) await vault.remove(row.id, row.version);
        else await vault.clear();
        if (!dialog.current) return;
        setRows(current => row ? current.filter(item => item.id !== row.id) : []);
        if (!row) setQuery('');
        await onDelete(row?.id ?? null);
      }
      confirm(null);
    });
  }

  function content() {
    if (request) return <Confirmation request={request} busy={busy} cancel={() => confirm(null)} accept={remove}/>;
    if (vault && rows) return <Conversations {...{rows, query, setQuery, currentId, busy}}
      openingId={pending?.openingId} open={row => run(() => onOpen(row), row.id)} remove={row => confirm({kind:'one', row})}/>;
    if (!vault && exists !== null) return <Access create={!exists} hasCurrent={hasCurrent}
      busy={busy} linked={linked} canUseKey={canUseKey} unlockKey={unlockKey} submit={submit} reset={() => confirm({kind:'reset'})}/>;
    if (error) return <button className="private-history-secondary" type="button" onClick={() => {
      setError(''); refresh(value => value + 1);
    }}>Повторить</button>;
    return <HistoryProgress skeleton={!!vault}>
      {!vault ? 'Проверяю хранилище…' : progress
        ? `Расшифровываю диалоги · ${progress.done} из ${progress.total}`
        : 'Расшифровываю диалоги…'}
    </HistoryProgress>;
  }

  return <dialog className="private-history" aria-labelledby="private-history-heading" ref={dialog}
    onCancel={event => {event.preventDefault(); if (!busy) request ? confirm(null) : onClose();}}>
    <header>
      <History size={21}/><h2 id="private-history-heading">Приватная история</h2>
      <button type="button" className="private-history-icon" onClick={onClose} disabled={busy} aria-label="Закрыть историю"><X size={19}/></button>
    </header>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {pending?.label && (!vault || rows) && <HistoryProgress>{pending.label}</HistoryProgress>}
    {content()}
    {vault && !request && <footer>
      <p>{hasCurrent ? 'Блокировка выключит сохранение и очистит активный чат. Записи в истории останутся.'
        : 'Приватные диалоги сохраняются только в этой вкладке.'}</p>
      {(canUseKey || linked) && <details key={String(linked)}>
        <summary>{linked?'Passkey подключён · Управление':'Подключить Passkey'}</summary>
        <form className="private-history-form" autoComplete="off" onSubmit={manageKey}>
          <p>{linked?'Отключение сохранит историю и ключ входа в аккаунт. Для открытия истории понадобится фраза.':
            'Используйте ключ из профиля с поддержкой PRF. Для подключения введите фразу истории и подтвердите действие на устройстве.'}</p>
          <label>Парольная фраза истории<input type="password" name="phrase" autoComplete="off" required disabled={busy}/></label>
          <button type="submit" className="private-history-secondary" disabled={busy}><Fingerprint size={17}/>
            {linked?'Отключить Passkey для истории':'Подключить Passkey'}</button>
        </form>
      </details>}
      <details><summary>Как хранится история</summary><p>{details} {reminder}</p></details>
      <div className="private-history-actions">
        {!!rows?.length && <button type="button" className="private-history-clear" disabled={busy} onClick={() => confirm({kind:'all'})}>
          <Trash2 size={15}/>Очистить историю</button>}
        <button type="button" className="private-history-secondary" disabled={busy} onClick={() => run(onLock)}>
          <LockKeyhole size={15}/>Заблокировать</button>
      </div>
    </footer>}
  </dialog>;
}

export default function PrivateHistory(props) {
  return <HistoryDialog key={props.owner} {...props}/>;
}
