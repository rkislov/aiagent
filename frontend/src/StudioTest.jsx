import React, {useEffect, useRef, useState} from 'react';
import {ArrowDownLeft, ArrowUpRight, Check, ChevronDown, CircleAlert, FlaskConical, Play,
  RotateCcw, ShieldCheck, SlidersHorizontal, Square, X} from 'lucide-react';
import {asRate, costText, examples, validateTest} from './studio-test';
import Markdown from './Markdown';

const count = n=>n==null?'—':n.toLocaleString('ru-RU');
const approvalText = {always:'С подтверждением', conditional:'По условию', auto:'Автоматически', none:'Инструкция', unavailable:'Недоступно'};
const kindText = {guide:'Markdown', mcp:'MCP', subagent:'Помощник'};
const post = (body,signal)=>({method:'POST',body,signal});

function Permissions({items}) {
  const personal = items.filter(p=>!p.implicit), defaults = items.filter(p=>p.implicit);
  function list(rows) {
    return rows.map(p=><div key={p.kind+p.name} className="trial-permission">
      <div><strong>{kindText[p.kind] && kindText[p.kind]+' · '}{p.title}</strong>
        <span data-policy={p.approval}>{approvalText[p.approval]}</span></div>
      {p.details.map((line,i)=><small key={i}>{line}</small>)}
    </div>);
  }
  const missing = items.filter(p=>p.approval==='unavailable').length;
  return <details className="trial-permissions">
    <summary><ShieldCheck size={16}/><span>Разрешения в чате</span>
      <span>{missing ? 'Недоступно · '+missing : personal.length+' выбрано · '+defaults.length+' базовых'}</span><ChevronDown size={15}/></summary>
    {list(personal)}
    {!!defaults.length && <details><summary>Базовые инструменты · {defaults.length}<ChevronDown size={15}/></summary>{list(defaults)}</details>}
  </details>;
}

function savedRate(key) {
  try {return asRate(JSON.parse(localStorage.getItem(key)));} catch {return null;}
}

function Meter({plan, usage, rateKey}) {
  const [custom,setCustom] = useState(()=>savedRate(rateKey));
  const fields = custom || plan.rate || {input:'',output:'',currency:'USD'};
  const rate = asRate(fields);
  const tokens = usage || plan.estimate;
  const amount = costText(tokens,rate);
  const update = patch=>{
    const value = patch && {...fields,...patch};
    setCustom(value);
    const saved=asRate(value);
    try {
      if(saved) localStorage.setItem(rateKey,JSON.stringify(saved));
      else localStorage.removeItem(rateKey);
    } catch { /* The current tab still has the rate. */ }
  };
  return <div className="trial-meter">
    <div className="trial-summary">
      <div><small>{!usage?'Оценка с лимитом':usage.estimated?'Оценка расхода':'По данным модели'}</small>
        <strong>{count(tokens.total_tokens)} <span>токенов</span></strong></div>
      <div><small>Оценка стоимости</small><strong>{plan.demo?'Бесплатно':amount}</strong></div>
    </div>
    {tokens.input_tokens!=null ? <div className="trial-split">
      <span><ArrowDownLeft size={14}/>Вход {count(tokens.input_tokens)}</span>
      <span><ArrowUpRight size={14}/>Выход {!usage && 'до '}{count(tokens.output_tokens)}</span>
    </div> : <small>Провайдер сообщил только общий расход.</small>}
    {usage && <small>До запуска · {count(plan.estimate.total_tokens)} токенов {rate && '· '+costText(plan.estimate,rate)}</small>}
    {!plan.demo && <details className="trial-rates">
      <summary><SlidersHorizontal size={14}/>{!rate?'Указать тариф':custom?'Свой тариф':plan.peak_rate?'Пиковый тариф':'Базовый тариф'}<ChevronDown size={14}/></summary>
      <small>Цена за 1 млн токенов. Ставки сохраняются в этом браузере для выбранной модели.</small>
      <div>
        {['input','output'].map(key=><label key={key}>{key==='input'?'Вход':'Выход'}
          <input type="text" inputMode="decimal" maxLength={18} placeholder="0,00" value={fields[key]}
            onKeyDown={e=>{if(e.key==='Enter')e.preventDefault();}} onChange={e=>update({[key]:e.target.value})}/></label>)}
        <label>Валюта<select value={fields.currency} onChange={e=>update({currency:e.target.value})}>
          {['USD','RUB','EUR'].map(code=><option key={code}>{code}</option>)}</select></label>
      </div>
      {custom && !rate && <small role="alert">Укажите обе ставки от 0 до 1 млрд.</small>}
      {custom && <button className="studio-link" type="button" onClick={()=>update(null)}><RotateCcw size={12}/>Сбросить тариф</button>}
      <small>Ориентировочная сумма без учёта кэша, скидок и дополнительных услуг.</small>
    </details>}
  </div>;
}

function Result({data,permissions}) {
  return <div className="trial-result" aria-live="polite">
    <strong><Check size={16}/>{data.demo?'Демонстрация':'Результат теста'}</strong>
    {data.answer && <Markdown text={data.answer}/>}
    {!!data.calls.length && <>
      <small>Предложенные действия не выполнялись</small>
      {data.calls.map((call,i)=><div className="trial-call" key={i}>
        {permissions.find(p=>p.name===call.name)?.title||call.name}
        {!call.available && <span> · нет доступа</span>}
      </div>)}
    </>}
  </div>;
}

export default function StudioTest({api, draft, workspace, trial, changeTrial, running, setRunning, close}) {
  const [preview,setPreview] = useState(null);
  const [reload,refresh] = useState(0);
  const [error,setError] = useState('');
  const [stopping,setStopping] = useState(false);
  const controller=useRef(null), panel=useRef(null), positioned=useRef(false);
  const [editing,edit]=useState(false);
  const {message,max_output,result}=trial;
  const payload = {agent:{...draft,name:draft.name||'studio_draft'},message,max_output};
  const reason = validateTest(payload,workspace.models);
  const body = JSON.stringify(payload);
  const current = preview?.body===body ? preview : null;
  const plan = current?.data;
  const tested = result?.body===body ? result.data : null;
  const rateKey=JSON.stringify(['studio-rate',workspace.current_user?.id || 'local',draft.model,plan?.rate_scope]);
  const example = Object.keys(examples).find(key=>examples[key]===message);
  const blocked = plan && (plan.missing_key || !plan.estimate.output_tokens);
  useEffect(()=>{
    if(reason) return;
    const abort = new AbortController();
    const timer=setTimeout(async()=>{
      try {
        const data = await api('/studio/preview',post(body,abort.signal));
        if(!abort.signal.aborted) setPreview({body,data});
      } catch(err) {
        if(!abort.signal.aborted) setPreview({body,error:err.message});
      }
    },350);
    return ()=>{clearTimeout(timer);abort.abort();};
  },[api,body,reason,reload]);
  useEffect(()=>{setError('');},[body]);
  useEffect(()=>()=>{const active=controller.current;if(active){active.stop().catch(()=>{});active.abort.abort();}},[]);
  useEffect(()=>{
    // Position after the initial quote, never while editing the instruction below it.
    if(!current && !reason) return;
    const target=panel.current;
    const rect=target.getBoundingClientRect();
    if((!positioned.current || tested) && (rect.top<80 || rect.bottom > window.innerHeight-18))
      target.scrollIntoView({block:'start'});
    positioned.current=true;
  },[tested,!!current,!!reason]);

  async function stop() {
    const active=controller.current;
    if(!active || stopping) return;
    setStopping(true);
    try {
      for(let i=0;i<3 && active===controller.current;i++){
        if((await active.stop()).stopping) return;
        await new Promise(resolve=>setTimeout(resolve,200));
      }
    } catch { /* Leave the response connected if cancellation is not confirmed. */ }
    if(controller.current===active) {
      setError('Не удалось подтвердить остановку. Повторите попытку.');
      setStopping(false);
    }
  }

  async function run() {
    if(!plan || blocked || reason || controller.current) return;
    const abort = new AbortController();
    const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
    controller.current = {abort, stop:()=>api('/studio/run/'+request_id+'/cancel',{...post('{}'),keepalive:true})};
    setError('');setRunning(true);changeTrial({result:null});
    try {
      const request=JSON.stringify({...payload,request_id,fingerprint:plan.fingerprint});
      const data=await api('/studio/run',post(request,abort.signal));
      if(!abort.signal.aborted) {
        edit(false);
        changeTrial({result:{body,data,plan}});
      }
    } catch(err) {
      setError(abort.signal.aborted?'Тест остановлен':err.message);
    } finally {
      controller.current=null;
      setStopping(false);
      setRunning(false);
      refresh(x=>x+1);
    }
  }

  return <section className="studio-card trial" aria-label="Тест агента" ref={panel}>
    <div className="studio-row"><h2><FlaskConical size={18}/>Тест агента</h2>
      <button type="button" aria-label="Вернуться к навыкам" title="Вернуться к навыкам" disabled={running} onClick={close}><X size={17}/></button>
    </div>
    {tested && !editing ? <button className="trial-edit" type="button" onClick={()=>edit(true)}>
      <span>{message}</span>Изменить</button> : <div className="trial-task">
      <div className="studio-row"><label htmlFor="trial-task">Тестовое задание</label>
        <select aria-label="Пример задания" disabled={running} value={example||''}
                onChange={e=>changeTrial({message:examples[e.target.value]||''})}>
          <option value="">Свой пример</option>
          {Object.keys(examples).map(key=><option key={key}>{key}</option>)}
        </select></div>
      <textarea id="trial-task" rows={4} maxLength={32000} placeholder="Напишите задание для агента" disabled={running}
        value={message} onChange={e=>changeTrial({message:e.target.value})}/>
      <div className="studio-row"><label htmlFor="trial-output">Лимит ответа</label>
        <select id="trial-output" value={max_output} disabled={running} onChange={e=>changeTrial({max_output:Number(e.target.value)})}>
          {[256,512,1024,2048,4096].map(n=><option value={n} key={n}>{count(n)} токенов</option>)}
        </select></div>
    </div>}
    {plan && !reason && <>
      <Meter key={rateKey} plan={tested?result.plan:plan} usage={tested?.usage} rateKey={rateKey}/>
      {tested && <Result data={tested} permissions={plan.permissions}/>}
      <Permissions items={plan.permissions}/>
      {tested && plan.fingerprint!==result.plan.fingerprint && !blocked &&
        <small>Новая оценка для повтора · {count(plan.estimate.total_tokens)} токенов</small>}
      {plan.remaining!=null && <small>Доступно по бюджету · {count(plan.remaining)} токенов
        {!blocked && plan.estimate.output_tokens<max_output && ' · лимит ответа уменьшен'}</small>}
    </>}
    {reason || current?.error || blocked ? <div role="alert" className="trial-warning"><CircleAlert size={16}/>
      {reason || current?.error || (plan?.missing_key ? 'Добавьте API-ключ в настройках модели.' :
        'Недостаточно токенов для теста. Проверьте бюджет.')}
      {(current?.error || blocked) && <button type="button" className="studio-link" onClick={()=>refresh(x=>x+1)}>Обновить</button>}</div>
      : !plan && <small role="status">Оцениваю запрос…</small>}
    {error && <small className="trial-warning" role="alert">{error}</small>}
    <div className="trial-dispatch">
      {running ? <button className="button secondary" type="button" disabled={stopping} onClick={stop}><Square size={14}/>{stopping?'Останавливаю…':'Остановить тест'}</button> :
        <button className="button primary" type="button" disabled={!plan||blocked||!!reason} onClick={run}><Play size={15}/>{tested?'Повторить тест':'Запустить тест'}</button>}
      <small>{plan?.demo?'Демо без обращения к модели.':<>Модель <b>{draft.model}</b> получит задание, инструкции и описания инструментов. Один шаг, возможна оплата.</>} Действия не выполняются. Текст не попадает в историю чатов.</small>
    </div>
  </section>;
}
