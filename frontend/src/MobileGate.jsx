import React,{useEffect,useState,useRef} from 'react';
import {Fingerprint} from 'lucide-react';
import {startRegistration,startAuthentication} from '@simplewebauthn/browser';

export const installed = navigator.standalone===true || window.matchMedia('(display-mode: standalone)').matches;
if ('serviceWorker' in navigator && window.isSecureContext && location.pathname==='/') {
  navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(()=>{});
}

async function post(path,body) {
  const response=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),cache:'no-store'});
  if(response.status===401){location.replace('/');throw Error('Сеанс завершён');}
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'Повторите вход');
  return data;
}

export default function MobileGate({children,user,registration,onRegister,signedWithKey}) {
  const [unlocked,setUnlocked]=useState(Boolean(signedWithKey)&&!document.hidden);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const pending=useRef(false);
  const [opened,setOpened]=useState(unlocked);
  useEffect(()=>{
    function lock(){
      if(pending.current)return;
      document.documentElement.classList.add('app-locked');
      setUnlocked(false);
    }
    function visibility(){if(document.hidden)lock();}
    document.addEventListener('visibilitychange',visibility);
    window.addEventListener('pagehide',lock);
    return ()=>{
      document.removeEventListener('visibilitychange',visibility);
      window.removeEventListener('pagehide',lock);
      document.documentElement.classList.remove('app-locked');
    };
  },[]);
  async function unlock(){
    pending.current=true;setBusy(true);setError('');
    try {
      if(registration){
        const credential=await startRegistration({optionsJSON:{...registration,extensions:{...registration.extensions,prf:{}}}});
        await post('passkeys/verify',{credential});
        onRegister();
      }else{
        const optionsJSON=await post('passkeys/unlock/options',{});
        const credential=await startAuthentication({optionsJSON});
        const result=await post('passkeys/unlock/verify',{credential});
        if(result.user!==user.id){location.replace('/');return;}
      }
      if(!document.hidden){
        document.documentElement.classList.remove('app-locked');
        setOpened(true);setUnlocked(true);
      }
    }catch(e){setError(e.name==='NotAllowedError'?'Проверка отменена. Попробуйте ещё раз.':e.message);}
    finally{pending.current=false;setBusy(false);}
  }
  return <>
    {opened&&<React.Activity mode={unlocked?'visible':'hidden'}>{children}</React.Activity>}
    {!unlocked&&<section className="mobile-gate panel">
    <img width="58" height="58" src="/static/favicon.svg" alt="aiagent"/>
    <h1>{registration?'Настройте ключ доступа':'Приложение заблокировано'}</h1>
    <p>Подтвердите доступ с помощью Face ID, Touch ID или системной проверки устройства.</p>
    {error&&<p role="alert">{error} Если ключ ещё не создан или время настройки истекло, выйдите и войдите заново.</p>}
    <button className="button primary full" disabled={busy} onClick={unlock}><Fingerprint size={19}/>{registration?'Создать ключ':'Разблокировать'}</button>
    <button className="button secondary full" disabled={busy} onClick={async()=>{try{await post('auth/logout',{});location.replace('/');}catch(e){setError(e.message);}}}>Выйти</button>
  </section>}
  </>;
}
