import React, {useEffect, useState} from 'react';
import {Building2, KeyRound, Cable, Check, Save} from 'lucide-react';

const types = {ad:'Microsoft Active Directory', 'samba-ad':'Samba AD DC', freeipa:'FreeIPA'};
const endpoint = '/admin/identity';

export default function CorporateLogin({api}) {
  const [settings,setSettings] = useState(null);
  const [kind,setKind] = useState('ldap');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [result,setResult] = useState('');
  useEffect(() => {
    api(endpoint).then(setSettings).catch(e=>setError(e.message));
  },[api]);
  if (!settings) return <p role="status">{error || 'Загружаю настройки входа…'}</p>;
  const draft = settings[kind], ldap = kind==='ldap', ipa = draft.type==='freeipa';
  const reset = () => {setError('');setResult('');};
  function change(key,value) {
    reset();
    setSettings(prev=>({...prev,[kind]:{...prev[kind],[key]:value}}));
  }
  function field(key,label,hint,options={}) {
    return <label>{label}<input value={draft[key]||''} autoComplete="off" spellCheck={false}
      placeholder={hint} onChange={e=>change(key,e.target.value)} {...options}/></label>;
  }
  async function submit(test) {
    setBusy(true);reset();
    const {has_secret,...body} = draft;
    for (const k in body) if(typeof body[k]==='string' && k!=='secret') body[k]=body[k].trim();
    if (!ldap) body.issuer=body.issuer.replace(/\/+$/,'');
    try {
      const response=await api(endpoint+'/'+kind+(test?'/test':''),{method:test?'POST':'PUT',body:JSON.stringify(body)});
      if(test) setResult(ldap?'Служебный вход и чтение каталога доступны. Настройки не изменены.':
        'Realm и ключи подписи доступны. Client ID и секрет проверяются при входе.');
      else {
        setSettings(prev=>({...prev,[kind]:response}));
        setResult(response.enabled?'Настройки применены. Проверьте вход в отдельном окне.':'Вход отключён. Настройки сохранены.');
      }
    } catch(e) {if(e.name!=='AbortError')setError(e.message);}
    finally {setBusy(false);}
  }
  return <section className="identity-panel floating-tile">
    <h2>Корпоративный вход</h2>
    <p>Локальный вход останется доступен. Настройки применяются сразу и завершают сеансы выбранного подключения.</p>
    <nav className="button-row" aria-label="Способ подключения">
      {[[Building2,'ldap','LDAP'],[KeyRound,'keycloak','Keycloak']].map(([Icon,id,title])=>
        <button key={id} disabled={busy} type="button" aria-pressed={kind===id}
          className={'button '+(kind===id?'primary':'secondary')} onClick={()=>{reset();setKind(id);}}>
          <Icon size={16}/>{title}</button>)}
    </nav>
    {ldap && settings.ldap_managed ? <p>Параметры задаёт файл AIAGENT_LDAP_CONFIG. {settings.ldap_active?'Каталог подключён.':'Не удалось прочитать конфигурацию.'} Для управления через сайт отключите переменную на сервере и перезапустите службу.</p> :
    <form onSubmit={e=>{e.preventDefault();submit(false);}}>
      <fieldset disabled={busy} key={kind}>
        <label className="identity-full identity-toggle"><input type="checkbox" checked={draft.enabled}
          onChange={e=>change('enabled',e.target.checked)}/>Разрешить вход через {ldap?'LDAP':'Keycloak'}</label>
        {ldap ? <>
          <label>Каталог<select value={draft.type} onChange={e=>change('type',e.target.value)}>
            {Object.entries(types).map(([v,label])=><option value={v} key={v}>{label}</option>)}
          </select></label>
          {field('url','Адрес LDAPS',ipa?'ldaps://ipa.example.org:636':'ldaps://dc01.example.org:636')}
          {field('base_dn','Базовый DN',ipa?'cn=users,cn=accounts,dc=example,dc=org':'DC=example,DC=org')}
          {field('bind_dn','DN служебной учётной записи',ipa?'uid=reader,cn=users,cn=accounts,dc=example,dc=org':'CN=reader,OU=Service,DC=example,DC=org')}
          {field('access_group_dn','DN группы доступа (необязательно)',ipa?'cn=staff,cn=groups,cn=accounts,dc=example,dc=org':'CN=staff,OU=Groups,DC=example,DC=org')}
        </> : <>
          {field('issuer','Адрес realm','https://sso.example.org/realms/company',{className:'identity-url'})}
          {field('client_id','Client ID','aiagent')}
          {field('group','Группа в ID-токене (необязательно)','/employees')}
        </>}
        {field('secret',ldap?'Пароль служебной записи':'Client secret',draft.has_secret?'Сохранён. Оставьте пустым для повторного использования':'Введите значение',
          {type:'password',autoComplete:'new-password'})}
        {!ldap && <label className="identity-full">Valid redirect URI в Keycloak<input readOnly onFocus={e=>e.target.select()} value={settings.callback}/></label>}
        <details className="identity-full"><summary>Сертификаты и дополнительные параметры</summary>
          {ldap && field('id','Идентификатор каталога','company-directory')}
          <label>Сертификаты CA в формате PEM<textarea rows={4} value={draft.ca_pem}
            placeholder="Оставьте пустым для системных корневых сертификатов" onChange={e=>change('ca_pem',e.target.value)}/></label>
          <small>{ldap?'Для другого каталога укажите новый идентификатор. ':''}При смене адреса, сертификата или учётной записи введите секрет заново.</small>
        </details>
        <div className="button-row identity-full">
          <button type="button" className="button secondary" onClick={()=>submit(true)}><Cable size={16}/>Проверить подключение</button>
          <button className="button primary"><Save size={16}/>Сохранить</button>
        </div>
      </fieldset>
    </form>}
    {busy && <p role="status">Проверяю параметры…</p>}
    {error && <p role="alert" className="account-editor-error">{error}</p>}
    {result && <p role="status"><Check size={16}/> {result}</p>}
  </section>;
}
