import React, {useEffect, useRef, useState} from 'react';
import {ArrowDownLeft, ArrowUpRight, CircleAlert, Columns2, FlaskConical, Play, Square, X} from 'lucide-react';
import {costText, trialRequest, validateTest} from './studio-test';
import {count, Permissions, rateKey, RateEditor, Result, TrialTask, useTrialRates} from './TrialFields';
import StudioCompare from './StudioCompare';

const post = (body,signal)=>({method:'POST',body,signal});

function Meter({plan, usage, rateKey}) {
  const editor = useTrialRates()(plan,rateKey);
  const {rate} = editor;
  const tokens = usage || plan.estimate;
  const amount = costText(tokens,rate);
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
    <RateEditor {...editor}/>
  </div>;
}

export default function StudioTest({api, draft, workspace, trial, changeTrial, running, setRunning, chooseModel, close}) {
  const [comparing,compare] = useState(false);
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
  const tariff=rateKey(workspace,draft.model,plan);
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
    const active=trialRequest(api);
    const {abort,request_id}=active;
    controller.current = active;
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
      <span>{message}</span>Изменить</button> : <TrialTask message={message} max_output={max_output} changeTrial={changeTrial} running={running}/>}
    {plan && !reason && !comparing && <>
      <Meter key={tariff} plan={tested?result.plan:plan} usage={tested?.usage} rateKey={tariff}/>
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
      <button className="button secondary" type="button" disabled={running} onClick={()=>compare(true)}>
        <Columns2 size={16}/>Сравнить модели</button>
      <small>{plan?.demo?'Демо без обращения к модели.':<>Модель <b>{draft.model}</b> получит задание, инструкции и описания инструментов. Один шаг, возможна оплата.</>} Действия не выполняются. Текст не попадает в историю чатов.</small>
    </div>
    {comparing && <StudioCompare api={api} draft={draft} workspace={workspace} trial={trial}
      setRunning={setRunning} close={(patch,model)=>{
        changeTrial(patch);
        if(model) chooseModel(model);
        compare(false);
        refresh(x=>x+1);
      }}/>}
  </section>;
}
