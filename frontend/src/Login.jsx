import React,{useState,useEffect} from 'react';
import {browserSupportsWebAuthn, startAuthentication} from '@simplewebauthn/browser';
import AccountAccess from './AccountAccess';
export default function Login({children}) {
 const [state,setState]=useState(null),[username,setUsername]=useState(''),[password,setPassword]=useState(''),[challenge,setChallenge]=useState(null),[code,setCode]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[backup,setBackup]=useState(null),[manage,setManage]=useState(false),[useBackup,setUseBackup]=useState(false),[action,setAction]=useState('recovery'),[newPassword,setNewPassword]=useState(''),[repeatPassword,setRepeatPassword]=useState(''),[target,setTarget]=useState(''),[domain,setDomain]=useState(false);
 async function request(path,body){const r=await fetch('/api/auth/'+path,{method:body?'POST':'GET',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const data=await r.json();if(!r.ok)throw Error(data.detail||'Ошибка входа');return data}
 useEffect(()=>{request('state').then(setState).catch(e=>setError(e.message))},[]);
 const [access,setAccess]=useState(null);
 const [offerPasskey,setOfferPasskey]=useState(false),[startAddingPasskey,setStartAddingPasskey]=useState(false);
 const passkeyOfferKey=user=>`aiagent-passkey-offer-${user.id}`;
 async function finishPasswordSignIn(){
  const signedIn=await request('state');
  if(signedIn.authenticated&&signedIn.passkeys_available&&browserSupportsWebAuthn()){
   let dismissed=false;
   try{dismissed=Boolean(localStorage.getItem(passkeyOfferKey(signedIn.user)));}catch{}
   if(!dismissed){
    try{
     const response=await fetch('/api/passkeys');
     if(response.ok&&!(await response.json()).length)setOfferPasskey(true);
    }catch{}
   }
  }
  setState(signedIn);
 }
 function finishPasskeyOffer(add){
  setOfferPasskey(false);
  if(add){setStartAddingPasskey(true);setAccess('passkeys');}
  else{try{localStorage.setItem(passkeyOfferKey(state.user),'1');}catch{}}
 }
 async function passkeySignIn(){
  setBusy(true);setError('');
  try{
   const optionsJSON=await request('passkey/options',{});
   const credential=await startAuthentication({optionsJSON});
   await request('passkey/verify',{credential});
   setPassword('');setState(await request('state'));
  }catch(error){setError(error.name==='NotAllowedError'?'Вход по ключу отменён или не найден подходящий ключ.':error.message);}
  finally{setBusy(false);}
 }
 async function submit(e){e.preventDefault();setBusy(true);setError('');try{if(manage && action==='password'){if(newPassword!==repeatPassword)throw Error('Пароли не совпадают');await request('password',{password,code,new_password:newPassword});location.reload()}else if(manage && action==='reset'){const r=await fetch('/api/users/reset-2fa',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:target,password,code})});const d=await r.json();if(!r.ok)throw Error(d.detail);setManage(false);setPassword('');setCode('');alert('2FA сброшена. Пользователю нужно заново настроить аутентификатор.')}else if(manage){const data=await request('recovery',{password,code});setBackup(data.recovery_codes);setPassword('');setCode('')}else if(challenge){const data=await request('verify',{challenge:challenge.challenge,code});setCode('');setChallenge(null);if(data.recovery_codes)setBackup(data.recovery_codes);else await finishPasswordSignIn()}else{if(state.setup)await request('setup',{username,password});setChallenge(await request('login',{username:domain && state.directory_enabled ? 'ldap:' + username.trim() : username,password}));setPassword('')}}catch(e){setError(e.message)}finally{setBusy(false)}}
 function download(){const url=URL.createObjectURL(new Blob(['aiagent — резервные коды\nКаждый код используется один раз, вместе с паролем.\n\n'+backup.join('\n')],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='aiagent-recovery-codes.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
 const card={maxWidth:490,margin:'8vh auto',padding:25};
 if(state?.authenticated&&access)return <AccountAccess kind={access} startAdding={startAddingPasskey}
  username={state.user?.username} passkeysAvailable={state.passkeys_available} close={()=>{
  setAccess(null);setStartAddingPasskey(false);
 }}/>;
 if(state?.authenticated&&offerPasskey)return <section style={card} className="panel" aria-labelledby="passkey-offer-title">
  <h1 id="passkey-offer-title">Настроить вход по ключу доступа</h1>
  <p>Входите с помощью Touch ID или другого способа разблокировки вашего устройства.</p>
  <div className="button-row">
   <button className="button primary" onClick={()=>finishPasskeyOffer(true)}>Добавить ключ доступа</button>
   <button className="button secondary" onClick={()=>finishPasskeyOffer(false)}>Позже</button>
  </div>
 </section>;
 if(backup)return <div style={card} className="panel"><h1>Резервные коды</h1><p>Сохраните эти 10 кодов отдельно от устройства с аутентификатором. Каждый заменяет код 2FA один раз; пароль всё равно потребуется. Старые коды при перевыпуске недействительны.</p><pre style={{lineHeight:2,userSelect:'all'}}>{backup.join('\n')}</pre><p>Повторно посмотреть эти коды нельзя.</p><button className="button secondary full" onClick={download}>Скачать коды</button><button className="button primary full" onClick={async()=>{setBackup(null);setManage(false);if(manage)setState(await request('state'));else await finishPasswordSignIn()}}>Я сохранил коды — продолжить</button></div>;
 if(state?.authenticated&&!manage)return children(<details className="account-menu"><summary>Профиль</summary><div className="account-actions">{state.passkeys_available&&<button className="button secondary" onClick={()=>setAccess('passkeys')}>Ключи доступа</button>}<button className="button secondary" onClick={()=>setAccess('tokens')}>Токены API и MCP</button>{!state.user?.username?.startsWith('ldap:') && <button className="button secondary" onClick={()=>{setAction('password');setManage(true);setPassword('');setCode('');setError('')}}>Сменить пароль</button>}{state.user?.admin && <button className="button secondary" onClick={()=>{setAction('reset');setManage(true);setPassword('');setCode('');setError('')}}>Сбросить 2FA пользователя</button>}<button className="button secondary" onClick={()=>{setAction('recovery');setManage(true);setError('');setCode('');setPassword('')}}>Резервные коды</button><button className="button secondary" onClick={async()=>{await request('logout',{});location.reload()}}>Выйти · {state.user?.username}</button></div></details>);
 return <div style={card} className="panel"><h1 className="login-brand"><img src="/static/favicon.svg?v=20261209-workspace" alt=""/>aiagent</h1><h2>{manage?(action==='password'?'Смена пароля':action==='reset'?'Сброс 2FA пользователя':'Перевыпуск резервных кодов'):challenge?'Двухфакторная проверка':state?.setup?'Создание администратора':'Вход'}</h2>{error&&<p role="alert">{error}</p>}<form onSubmit={submit}>{manage?<><p>{action==='password'?'После смены пароля все сессии будут завершены.':action==='reset'?'Все сессии и резервные коды выбранного пользователя будут аннулированы. Пароль пользователя не меняется.':'Все прежние резервные коды будут заменены.'} Подтвердите свой пароль и новый код 2FA либо резервный код.</p>{action==='reset'&&<label>Логин пользователя<input required value={target} onChange={e=>setTarget(e.target.value)}/></label>}{action==='password'&&<><label>Новый пароль<input type="password" autoComplete="new-password" minLength={12} maxLength={256} required value={newPassword} onChange={e=>setNewPassword(e.target.value)}/></label><label>Повторите новый пароль<input type="password" autoComplete="new-password" required value={repeatPassword} onChange={e=>setRepeatPassword(e.target.value)}/></label></>}<label>Пароль<input type="password" required value={password} onChange={e=>setPassword(e.target.value)}/></label><label>Код 2FA или резервный код<input required value={code} onChange={e=>setCode(e.target.value)} autoComplete="one-time-code"/></label></>:challenge?<>{challenge.enroll&&<><p>Отсканируйте QR-код приложением-аутентификатором, затем введите шестизначный код.</p><img src={challenge.qr} alt="QR-код настройки TOTP 2FA" style={{width:240,maxWidth:'100%',display:'block',margin:'20px auto',background:'white'}}/><details><summary>Ввести секрет вручную</summary><pre>{challenge.secret}</pre></details></>}{!challenge.enroll&&<button type="button" className="button secondary" onClick={()=>{setUseBackup(!useBackup);setCode('')}}>{useBackup?'Использовать приложение-аутентификатор':'Нет доступа к приложению? Резервный код'}</button>}<label>{useBackup?'Резервный код':'Код 2FA'}<input autoComplete="one-time-code" inputMode={useBackup?'text':'numeric'} pattern={useBackup?undefined:'[0-9]{6}'} required value={code} onChange={e=>setCode(e.target.value)}/></label></>:<>{state?.directory_enabled && <label>Тип учётной записи<select disabled={busy} value={domain ? 'directory' : 'local'} onChange={event => {
   setDomain(event.target.value === 'directory');setUsername('');setPassword('');setError('');
  }}><option value="local">Локальная</option><option value="directory">Корпоративная</option></select></label>}<label>{domain ? 'Логин в каталоге' : 'Логин'}<input autoComplete="username"  required value={username} onChange={e=>setUsername(e.target.value)}/></label><label>Пароль<input type="password" autoComplete={state?.setup?'new-password':'current-password'} minLength={state?.setup ? 12 : undefined} required value={password} onChange={e=>setPassword(e.target.value)}/></label></>}<button className="button primary full" disabled={busy||!state}>{busy?'Проверка…':manage?(action==='password'?'Сменить пароль':action==='reset'?'Сбросить 2FA':'Заменить резервные коды'):challenge?'Подтвердить':'Продолжить'}</button>{manage&&<button type="button" className="button secondary full" onClick={()=>setManage(false)}>Отмена</button>}</form>
  {!manage&&!challenge&&!state?.setup&&state?.passkeys_available&&browserSupportsWebAuthn()&&<>
   <button className="button secondary full" type="button" disabled={busy} onClick={passkeySignIn}
    aria-describedby="passkey-sign-in-methods">Войти с ключом доступа</button>
   <p id="passkey-sign-in-methods">Touch ID, отпечаток пальца, распознавание лица или PIN устройства.</p>
  </>}
 </div>
}
