import React, {useState} from 'react';
import {Check, ChevronDown, RotateCcw, ShieldCheck, SlidersHorizontal} from 'lucide-react';
import {asRate, examples} from './studio-test';
import Markdown from './Markdown';

export const count = n=>n==null?'—':n.toLocaleString('ru-RU');
const approvalText = {always:'С подтверждением', conditional:'По условию', auto:'Автоматически', none:'Инструкция', unavailable:'Недоступно'};
const kindText = {guide:'Markdown', mcp:'MCP', subagent:'Помощник'};
export function Permissions({items}) {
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


export function rateKey(workspace,model,plan) {
  return JSON.stringify(['studio-rate',workspace.current_user?.id || 'local',model,plan?.rate_scope]);
}

export function useTrialRates() {
  const [customs,setCustoms]=useState({});
  return (plan,key)=>trialRate(plan,key,customs[key]===undefined?savedRate(key):customs[key],
    value=>setCustoms(prev=>({...prev,[key]:value})));
}

function trialRate(plan,rateKey,custom,setCustom) {
  const fields = custom || plan.rate || {input:'',output:'',currency:'USD'};
  const rate = asRate(fields);
  const update = patch=>{
    const value = patch && {...fields,...patch};
    setCustom(value);
    const saved=asRate(value);
    try {
      if(saved) localStorage.setItem(rateKey,JSON.stringify(saved));
      else localStorage.removeItem(rateKey);
    } catch { /* The current tab still has the rate. */ }
  };
  return {plan,custom,fields,rate,update};
}

export function RateEditor({plan,custom,fields,rate,update}) {
  return !plan.demo && <details className="trial-rates">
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
    </details>;
}

export function TrialTask({message,max_output,changeTrial,running,prefix='trial'}) {
  const example = Object.keys(examples).find(key=>examples[key]===message);
  return <div className="trial-task">
      <div className="studio-row"><label htmlFor={prefix+"-task"}>Тестовое задание</label>
        <select aria-label="Пример задания" disabled={running} value={example||''}
                onChange={e=>changeTrial({message:examples[e.target.value]||''})}>
          <option value="">Свой пример</option>
          {Object.keys(examples).map(key=><option key={key}>{key}</option>)}
        </select></div>
      <textarea id={prefix+"-task"} rows={4} maxLength={32000} placeholder="Напишите задание для агента" disabled={running}
        value={message} onChange={e=>changeTrial({message:e.target.value})}/>
      <div className="studio-row"><label htmlFor={prefix+"-output"}>Лимит ответа</label>
        <select id={prefix+"-output"} value={max_output} disabled={running} onChange={e=>changeTrial({max_output:Number(e.target.value)})}>
          {[256,512,1024,2048,4096].map(n=><option value={n} key={n}>{count(n)} токенов</option>)}
        </select></div>
    </div>;
}

export function Result({data,permissions,compact=false}) {
  return <div className="trial-result" aria-live="polite">
    {!compact && <strong><Check size={16}/>{data.demo?'Демонстрация':'Результат теста'}</strong>}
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
