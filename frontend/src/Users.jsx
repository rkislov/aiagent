import CorporateLogin from './CorporateLogin';
import React, {useEffect, useRef, useState} from 'react';
import {ArrowUpRight, ArrowUpDown, ChevronUp, ChevronDown, Fingerprint, Plus, Search, ShieldCheck, ShieldMinus, X} from 'lucide-react';
import {browserSupportsWebAuthn, startAuthentication} from '@simplewebauthn/browser';
import Progress from './Progress';
import {directoryRows} from './users-table';
import UserGroups from './UserGroups';
import UserModels from './UserModels';
import {AdminBudget} from './TokenBudget';

const columns = [['username','Логин'],['admin','Роль'],['groups','Группы'],['disabled','Статус'],
  ['enrolled','2FA'],['active_sessions','Сеансы']];

const labels = {
  block: 'Заблокировать', unblock: 'Разблокировать', promote: 'Назначить администратором',
  demote: 'Снять роль администратора', reset_password: 'Сбросить пароль',
  reset_2fa: 'Сбросить 2FA', revoke_sessions: 'Завершить сессии',
};
const post = body => ({method: 'POST', body: JSON.stringify(body)});
const blankProof = {password: '', code: '', new_password: ''};

export default function Users({api, currentUser, notify, reportError, refresh}) {
  const [users, setUsers] = useState(null);
  const [groups, setGroups] = useState(null);
  const [tab, setTab] = useState('accounts');
  const [filter, setFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [selection, setSelection] = useState(null);
  const [action, setAction] = useState('');
  const [username, setUsername] = useState('');
  const [initial, setInitial] = useState('');
  const [proof, setProof] = useState(blankProof);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [success, setSuccess] = useState('');
  const [canUseKey, setCanUseKey] = useState(false);
  const [withPassword, setWithPassword] = useState(false);
  const reset = action === 'reset_password';
  const byKey = canUseKey && !withPassword;
  const details = useRef(null);
  const load = () => api('/users').then(setUsers);
  const loadGroups = () => api('/user-groups').then(rows => {
    setGroups(rows);
    setFilter(value => /^[a-f0-9]{32}$/.test(value) && !rows.some(group => group.id === value) ? 'all' : value);
  });

  useEffect(() => {load().catch(reportError); loadGroups().catch(reportError);}, [api]);
  useEffect(() => {
    if (!window.isSecureContext || !browserSupportsWebAuthn()) return;
    const controller = new AbortController();
    api('/passkeys', {signal:controller.signal, cache:'no-store'}).then(keys => {
      if (!controller.signal.aborted) setCanUseKey(keys.length > 0);
    }).catch(() => {});
    return () => controller.abort();
  }, [api, currentUser?.id]);
  useEffect(() => {
    const dialog = details.current;
    if (selection !== null && !dialog.open) dialog.showModal();
    if (selection === null && dialog.open) dialog.close();
  }, [selection]);

  function chooseAction(next) {
    setAction(next);
    setProof(blankProof);
    setWithPassword(false);
    setFormError('');
    setSuccess('');
  }

  function select(value) {
    setSelection(value);
    chooseAction('');
    setUsername('');
    setInitial('');
    setFormError('');
  }

  async function create(event) {
    event.preventDefault();
    setFormError('');
    setBusy(true);
    try {
      await api('/users', post({username, password: initial}));
      const created = username;
      select(created);
      setFilter('all');
      setSearch('');
      await load();
      notify('Пользователь создан. При первом входе потребуется настроить 2FA.');
    } catch (error) {
      setFormError(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function execute(event) {
    event.preventDefault();
    if (!action || !selection || busy) return;
    const draft = reset ? {username:selection, new_password:proof.new_password} : {username:selection, action};
    if (reset && (Array.from(proof.new_password).length < 12 || Array.from(proof.new_password).length > 256)) {
      setFormError('Новый пароль пользователя должен содержать от 12 до 256 символов.');
      return;
    }
    setFormError('');
    setBusy(true);
    let submitted = false;
    try {
      if (byKey) {
        const path = reset ? '/users/reset-password/passkey/' : '/users/manage/passkey/';
        const optionsJSON = await api(path+'options', post(draft));
        const credential = await startAuthentication({optionsJSON});
        submitted = true;
        await api(path+'verify', post({draft, credential}));
      } else {
        const endpoint = action === 'reset_2fa' ? '/users/reset-2fa' : '/users/manage';
        submitted = true;
        await api(endpoint, post({username:selection, action, ...proof}));
      }
      chooseAction('');
      setSuccess(reset ? 'Пароль пользователя '+selection+' изменён. Настройки 2FA сохранены.' : 'Учётная запись обновлена.');
      if (selection === currentUser?.username && action === 'revoke_sessions') {
        window.location.reload();
        return;
      }
      await load().catch(() => setFormError('Не удалось обновить список. Обновите страницу.'));
    } catch (error) {
      setProof({...blankProof, new_password:proof.new_password});
      if (byKey && (!submitted || error.status === 403)) setWithPassword(true);
      if (submitted && (!error.status || error.status >= 500)) {
        setFormError('Статус операции неизвестен. Проверьте результат перед повтором.');
      } else if (byKey && !submitted && !error.status) {
        setFormError('Ключ не подтверждён. Повторите проверку или используйте свой пароль и 2FA.');
      } else setFormError(error.message);
    } finally {
      setBusy(false);
    }
  }

  const [sort, setSort] = useState({key:'username', descending:false});
  const visible = directoryRows(users || [], groups, search, filter, sort);
  const chosen = users?.find(user => user.username === selection);
  const self = chosen?.id === currentUser?.id;
  const actions = chosen ? self ? ['revoke_sessions'] : [
    chosen.disabled ? 'unblock' : 'block', ...(/^(ldap|keycloak):/.test(chosen.username) ? [] : [chosen.admin ? 'demote' : 'promote', 'reset_password']), ...(chosen.enrolled ? ['reset_2fa'] : []), 'revoke_sessions',
  ] : [];

  return <section className="account-directory mx-auto" aria-labelledby="account-directory-title">
    <header className="account-directory-header flex flex-wrap items-center justify-between gap-3">
      <h1 id="account-directory-title">Пользователи</h1>
      {tab === 'accounts' && <button className="button primary" disabled={busy} onClick={() => select(false)}><Plus size={16}/>Добавить пользователя</button>}
    </header>
    <nav className="button-row account-tabs" aria-label="Управление пользователями">
      <button className={'button ' + (tab === 'accounts' ? 'primary' : 'secondary')} aria-pressed={tab === 'accounts'} onClick={() => setTab('accounts')}>Учётные записи</button>
      <button className={'button ' + (tab === 'groups' ? 'primary' : 'secondary')} aria-pressed={tab === 'groups'} onClick={() => setTab('groups')}>Группы доступа</button>
      <button className={'button ' + (tab === 'identity' ? 'primary' : 'secondary')} aria-pressed={tab === 'identity'} onClick={() => setTab('identity')}>Корпоративный вход</button>
    </nav>
    {tab === 'identity' && <CorporateLogin api={api}/>}
    {tab === 'groups' && <UserGroups api={api} users={users} groups={groups} reload={loadGroups} notify={notify} onChanged={() => refresh?.().catch(reportError)}/>}
    <div hidden={tab !== 'accounts'}>
    <div className="account-directory-filters grid gap-2">
      <div className="account-search-field relative min-w-0">
        <Search size={17} aria-hidden="true"/>
        <input type="search" aria-label="Поиск по логину" placeholder="Поиск по логину" value={search} onChange={event => setSearch(event.target.value)}/>
      </div>
      <select aria-label="Фильтр пользователей" value={filter} onChange={event => setFilter(event.target.value)}>
        <option value="all">Все пользователи</option>
        <option value="admins">Администраторы</option>
        <option value="blocked">Заблокированные</option>
        {!!groups?.length && <optgroup label="Группы">{groups.map(group => <option value={group.id} key={group.id}>{group.name}</option>)}</optgroup>}
      </select>
    </div>
    {!users && <Progress label="Загружаются учётные записи"/>}
    {users && !visible.length && <p className="account-directory-empty">Пользователи не найдены.</p>}
    {visible.length > 0 && <div className="users-scroll floating-tile" role="region" aria-label="Учётные записи" tabIndex={0}>
      <table className="users-table" aria-label="Пользователи">
        <thead><tr>{columns.map(([key, title]) => {
          const selected = sort.key === key;
          const Icon = !selected ? ArrowUpDown : sort.descending ? ChevronDown : ChevronUp;
          return <th scope="col" key={key} aria-sort={selected ? sort.descending ? 'descending' : 'ascending' : undefined}>
            <button type="button" onClick={() => setSort({key, descending:selected && !sort.descending})}>
              {title}<Icon size={14} aria-hidden="true"/>
            </button>
          </th>;
        })}<th scope="col">Действия</th></tr></thead>
        <tbody>{visible.map(user => <tr key={user.id}>
          <th scope="row"><button className="users-login" type="button" disabled={busy} aria-haspopup="dialog"
            onClick={() => select(user.username)}>{user.username}</button>{user.id === currentUser?.id && <span className="users-self">Вы</span>}
            {/^(ldap|keycloak):/.test(user.username) && <small>Корпоративный вход</small>}</th>
          <td>{user.admin ? 'Администратор' : 'Пользователь'}</td>
          <td>{groups ? user.groups || '—' : '…'}</td>
          <td><span className={'account-state ' + (user.disabled ? 'blocked' : 'active')}>{user.disabled ? 'Заблокирован' : 'Активен'}</span></td>
          <td><span className="users-factor">{user.enrolled ? <ShieldCheck size={15}/> : <ShieldMinus size={15}/>}
            {user.enrolled ? 'Включена' : 'Ожидает'}</span></td>
          <td>{user.active_sessions ?? '—'}</td>
          <td><button className="users-manage" type="button" disabled={busy}
            aria-label={'Управлять пользователем ' + user.username} aria-haspopup="dialog" onClick={() => select(user.username)}>
            Управлять <ArrowUpRight size={15} aria-hidden="true"/>
          </button></td>
        </tr>)}</tbody>
      </table>
    </div>}
    </div>
    <dialog className="account-editor floating-tile" ref={details} aria-labelledby="account-editor-title"
      onCancel={event => {event.preventDefault(); if (!busy) select(null);}}>
      <div className="account-editor-heading flex items-start justify-between gap-3">
        <div>
          <h2 id="account-editor-title">{chosen?.username || 'Новый пользователь'}</h2>
          {chosen && <p>{chosen.admin ? 'Администратор' : 'Пользователь'} · {chosen.enrolled ? '2FA включена' : '2FA не настроена'}</p>}
        </div>
        <button className="icon-button" type="button" aria-label="Закрыть" disabled={busy} onClick={() => select(null)}><X size={18}/></button>
      </div>
      {success && <p className="user-proof-note" role="status"><ShieldCheck size={17}/>{success}</p>}
      {selection === false && formError && <p className="account-editor-error" role="alert">{formError}</p>}
      {selection === false && <>
        <form onSubmit={create}>
          <label>Логин<input required pattern="[a-z][a-z0-9_]{2,40}" value={username} autoComplete="off" onChange={event => setUsername(event.target.value)}/></label>
          <label>Начальный пароль<input type="password" required minLength={12} maxLength={256} autoComplete="new-password" value={initial} onChange={event => setInitial(event.target.value)}/></label>
          <div className="button-row"><button className="button primary" disabled={busy}>Создать пользователя</button>
            <button type="button" className="button secondary" disabled={busy} onClick={() => select(null)}>Отмена</button></div>
        </form>
        {busy && <Progress label="Создаётся пользователь"/>}
      </>}
      {chosen && <>
        <UserModels key={'models-'+chosen.id} api={api} userId={chosen.id} busy={busy} setBusy={setBusy} notify={notify}
          onSaved={self && refresh ? () => refresh().catch(reportError) : undefined}/>
        <AdminBudget key={chosen.id} api={api} userId={chosen.id} busy={busy} setBusy={setBusy} notify={notify}/>
        <form onSubmit={execute}>
          <label>Действие<select value={action} disabled={busy} onChange={event => chooseAction(event.target.value)}>
            <option value="">Выберите действие</option>
            {actions.map(value => <option key={value} value={value}>{labels[value]}</option>)}
          </select></label>
          {action && <>
            {reset && <>
              <label>Новый пароль для {chosen.username}<input type="password" required minLength={12} maxLength={256}
                placeholder="От 12 до 256 символов" name="new-account-password" disabled={busy}
                autoComplete="section-target new-password" value={proof.new_password} onChange={event => setProof({...proof, new_password: event.target.value})}/></label>
              <p className="user-proof-note">Сеансы пользователя завершатся, ключи доступа и токены будут отозваны. 2FA сохранится.</p>
            </>}
            {!byKey && <>
              <p className="user-proof-note"><ShieldCheck size={17}/>Подтвердите действие от имени {currentUser?.username}. Используйте новый код 2FA или резервный код.</p>
              <input type="hidden" name="admin-login" autoComplete="section-admin username" value={currentUser?.username||''}/>
              <label>Ваш пароль администратора<input type="password" required disabled={busy} name="admin-password" autoComplete="section-admin current-password" value={proof.password}
                onChange={event => setProof({...proof, password: event.target.value})}/></label>
              <label>Ваш код 2FA или резервный код<input required disabled={busy} autoComplete="one-time-code" value={proof.code}
                onChange={event => setProof({...proof, code: event.target.value})}/></label>
            </>}
            {canUseKey && <button type="button" className="button secondary mb-3" disabled={busy}
              onClick={()=>{setWithPassword(byKey);setProof({...blankProof,new_password:proof.new_password});setFormError('');}}>
              {byKey?'Использовать пароль и 2FA':'Использовать ключ доступа'}</button>}
          </>}
          {formError && <p className="account-editor-error" role="alert">{formError}</p>}
          {action && <>
            <div className="button-row"><button className="button primary" disabled={busy}>{byKey?<><Fingerprint size={16}/>Подтвердить ключом</>:reset?'Сбросить пароль':'Подтвердить'}</button>
              <button type="button" className="button secondary" disabled={busy} onClick={() => select(selection)}>Отмена</button></div>
          </>}
        </form>
        {busy && <Progress label="Обновляется учётная запись"/>}
      </>}
    </dialog>
  </section>;
}
