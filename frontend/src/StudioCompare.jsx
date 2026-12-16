import React, {useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {Check, ChevronDown, Clock3, Columns2, Pencil, Play, Plus, Square, Star, X} from 'lucide-react';
import {amountText, costText, examples, trialRequest, validateTest} from './studio-test';
import {checkAnswer, criteriaFor, duration, highlights, totals} from './studio-compare';
import {count, Permissions, rateKey, RateEditor, Result, TrialTask, useTrialRates} from './TrialFields';

function Checks({criteria,change,quote}) {
  const {phrases,tool}=criteria;
  const tools=quote?.tools || [];
  const permissions=quote?.plans[0].permissions || [];
  const unavailable=!!(quote && tool && !tools.includes(tool));
  return <div className="compare-checks">
    <label htmlFor="compare-phrases">Ожидаемые слова или фразы</label>
    <textarea id="compare-phrases" rows={3} maxLength={2000}
      value={phrases} onChange={e=>change({...criteria,phrases:e.target.value})} placeholder="Необязательно"/>
    <small>Одна проверка на строку. Варианты разделите знаком |. Регистр не важен.</small>
    <label htmlFor="compare-tool">Ожидаемый инструмент</label>
    <select id="compare-tool" value={tool} onChange={e=>change({...criteria,tool:e.target.value})}>
      <option value="">Не проверять</option>
      {tool && !tools.includes(tool) && <option value={tool}>{tool}</option>}
      {tools.map(name=><option key={name} value={name}>{permissions.find(p=>p.name===name)?.title||name}</option>)}
    </select>
    {unavailable && <small className="trial-warning">У агента нет такого инструмента. Проверка не пройдёт.</small>}
    <small>Проверки выполняются в браузере. Точность и смысл ответа оцените вручную.</small>
  </div>;
}

function Summary({rows}) {
  const {tokens,unknown,estimated,amounts}=totals(rows);
  return <div className="compare-total">
    <strong>{estimated && '≈ '}{count(tokens)} токенов</strong>
    {amounts.map(([code,n])=><strong key={code}>≈ {amountText(n,code)}</strong>)}
    {!!unknown && <small>Без оценки цены · {unknown}</small>}
  </div>;
}

function Answer({row,criteria,leaders,running,onChange,onChoose,stop,selected}) {
  const {data,plan,rate,error,stopping,stopError,rating}=row;
  const {model,demo}=plan;
  const checks=data?checkAnswer(data,criteria):[];
  const cost=data && costText(data.usage,rate);
  return <article className="compare-answer" aria-label={model}>
    <div className="studio-row"><h3>{model}</h3>
      {demo && <small>Демо</small>}
      {!data && !error && <button className="studio-link" disabled={stopping} onClick={stop} aria-label={'Остановить '+model}>
        <Square size={13}/>{stopping?'Останавливаю…':'Остановить'}</button>}</div>
    {!data && !error && <small role="status">Жду ответа…</small>}
    {(error || stopError) && <small role="alert" className="trial-warning">{error||stopError}</small>}
    {data && <>
      {!demo && <div className="compare-metrics">
        <div><small>Время ответа</small><strong><Clock3 size={14}/>{duration(data.duration_ms)}</strong>
          {leaders.fastest===model && <b>Быстрее</b>}</div>
        <div><small>Токены</small><strong>{data.usage.estimated?'≈ ':''}{count(data.usage.total_tokens)}</strong></div>
        <div><small>Стоимость</small><strong>{cost==='—'?'—':'≈ '+cost}</strong>
          {leaders.cheapest===model && <b>Дешевле</b>}</div>
      </div>}
      {!demo && <small>{data.usage.input_tokens==null?'Провайдер сообщил только общий расход.':
        'Вход '+count(data.usage.input_tokens)+' · выход '+count(data.usage.output_tokens)}
        {!rate && ' · тариф не задан'}</small>}
      {!!checks.length && <details className="compare-hits">
        <summary>Пройдено проверок · {checks.filter(c=>c.passed).length} из {checks.length}<ChevronDown size={14}/></summary>
        {checks.map(({passed,label},i)=><div key={i}>
          {passed?<Check size={15} aria-label="Пройдено"/>:<X size={15} aria-label="Не пройдено"/>}{label}</div>)}
      </details>}
      <div className="compare-vote" role="group" aria-label={'Качество ответа '+model}>
        <small>Ваша оценка</small>
        {[1,2,3,4,5].map(n=><button key={n} aria-label={'Оценка '+n+' из 5'} aria-pressed={rating===n}
          onClick={()=>onChange({rating:n===rating?0:n})}><Star size={17} fill={n<=rating?'currentColor':'none'}/></button>)}
      </div>
      <Result data={data} permissions={plan.permissions} compact/>
      <button className="button secondary" disabled={running || selected} onClick={onChoose}>
        {selected?<><Check size={15}/>Модель агента</>:'Выбрать для агента'}</button>
    </>}
  </article>;
}

export default function StudioCompare({api,draft,workspace,trial,setRunning,close}) {
  const dialog=useRef(null), scroll=useRef(null), active=useRef(new Map());
  const previous=trial.comparison;
  const [task,setTask]=useState({message:trial.message,max_output:trial.max_output});
  const [models,setModels]=useState(()=>previous?.models.filter(m=>workspace.models.includes(m)) ||
    (workspace.models.includes(draft.model)?[draft.model]:[]));
  const [criteria,setCriteria]=useState(()=>previous?.message===task.message?previous.criteria:criteriaFor(task.message));
  const [preview,setPreview]=useState(null);
  const [reload,refresh]=useState(0);
  const [results,setResults]=useState(previous?.results);
  const [editing,setEditing]=useState(()=>!previous?.results || previous.results.body!==bodyFor(task,models));
  const [running,setBusy]=useState(false);
  const editor=useTrialRates();
  const available=workspace.models.filter(m=>!models.includes(m));
  function bodyFor(task,models) {
    return JSON.stringify({...task,models,agent:{...draft,model:models[0],name:draft.name||'studio_draft'}});
  }
  const body=bodyFor(task,models);
  const reason=models.length<2?'Выберите от двух до четырёх моделей.':validateTest(JSON.parse(body),workspace.models);
  const current=preview?.body===body && !reason ? preview : null;
  const quote=current?.data;
  const plans=quote?.plans || [];
  const rows=plans.map(plan=>editor(plan,rateKey(workspace,plan.model,plan)));
  const blocked=!quote || quote.over_budget || plans.some(p=>p.missing_key || !p.estimate.output_tokens);
  const real=plans.find(p=>!p.demo);
  const successes=results?.rows.filter(r=>r.data)||[];
  const leaders=running?{}:highlights(successes);
  function dismiss(model) {
    if(active.current.size || running) return;
    close({...task,comparison:{models,message:task.message,criteria,results:results?.body===body?results:null}},model);
  }
  function changeTask(patch) {
    if(patch.message!==undefined && (Object.values(examples).includes(patch.message) || Object.values(examples).includes(task.message)))
      setCriteria(criteriaFor(patch.message));
    setTask(t=>({...t,...patch}));
  }

  useEffect(()=>{
    const modal=dialog.current;
    modal.showModal();
    return ()=>{
      modal.close();
      for(const request of active.current.values()) {
        request.stop().catch(()=>{});
        request.abort.abort();
      }
      active.current.clear();
    };
  },[]);
  useEffect(()=>{
    if(!editing || reason) return;
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      try {
        const data=await api('/studio/compare/preview',{method:'POST',body,signal:controller.signal});
        if(!controller.signal.aborted) setPreview({body,data});
      } catch(err) {
        if(!controller.signal.aborted) setPreview({body,error:err.message});
      }
    },300);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[api,body,reason,editing,reload]);

  function update(model,patch) {
    setResults(prev=>({...prev,rows:prev.rows.map(r=>r.plan.model===model?{...r,...patch}:r)}));
  }
  async function stop(model) {
    const req=active.current.get(model);
    if(!req || req.stopping) return;
    req.stopping=true;
    update(model,{stopping:true,stopError:''});
    try {
      for(let i=0;i<3 && req===active.current.get(model);i++) {
        if((await req.stop()).stopping) return;
        await new Promise(resolve=>setTimeout(resolve,200));
      }
    } catch { /* Wait for the response unless the server confirms cancellation. */ }
    if(req===active.current.get(model)) {
      req.stopping=false;
      update(model,{stopping:false,stopError:'Не удалось подтвердить остановку. Повторите попытку.'});
    }
  }
  async function launch({plan}) {
    const {model,fingerprint}=plan;
    const request=trialRequest(api);
    active.current.set(model,request);
    const signal=request.abort.signal;
    try {
      const agent={...draft,name:draft.name||'studio_draft',model};
      const payload=JSON.stringify({...task,agent,request_id:request.request_id,fingerprint});
      const data=await api('/studio/run',{method:'POST',body:payload,signal});
      if(!signal.aborted) update(model,{data,stopError:''});
    } catch(err) {
      if(!signal.aborted) update(model,{error:err.message});
    } finally {
      active.current.delete(model);
    }
  }
  async function start() {
    if(blocked || running || active.current.size) return;
    setResults({body,quote,rows:rows.map(({plan,rate})=>({plan,rate}))});
    setEditing(false);
    setPreview(null);
    setBusy(true);
    setRunning(true);
    scroll.current.scrollTop=0;
    try {
      await Promise.all(rows.map(launch));
    } finally {
      setBusy(false);
      setRunning(false);
    }
  }
  function toggle() {
    setEditing(!editing);
    scroll.current.scrollTop=0;
  }
  return createPortal(<dialog className="template-dialog trial model-compare" ref={dialog} aria-labelledby="compare-title"
    onCancel={e=>{e.preventDefault();dismiss();}}>
    <div className="compare-head">
      <h2 id="compare-title"><Columns2 size={21}/>Сравнение моделей</h2>
      {running ? <button className="studio-link" onClick={()=>models.forEach(stop)}><Square size={14}/>Остановить все</button> :
        <button className="compare-icon" aria-label="Закрыть сравнение" onClick={()=>dismiss()}><X size={19}/></button>}
    </div>
    <div ref={scroll} className="compare-scroll">
      {editing ? <div className="compare-setup">
        <div>
          <TrialTask {...task} changeTrial={changeTask} prefix="compare"/>
          <Checks criteria={criteria} change={setCriteria} quote={quote}/>
          {quote && <Permissions items={plans[0].permissions}/>}
        </div>
        <div>
          <div className="studio-row"><h3>Модели</h3><small>{models.length} из 4</small></div>
          {models.map((model,i)=>{
            const item=rows[i], plan=item?.plan;
            return <div className="compare-choice" key={model}>
              <div className="studio-row">
                <strong>{model}</strong>
                <button aria-label={'Убрать '+model} className="compare-icon" onClick={()=>setModels(models.filter(m=>m!==model))}><X size={16}/></button>
              </div>
              {plan && <>
                {plan.missing_key ? <small className="trial-warning">Добавьте API-ключ в настройках или уберите модель.</small> :
                  plan.demo ? <small>Демонстрация · без расхода токенов</small> :
                  <small>{count(plan.estimate.total_tokens)} токенов · {item.rate?'≈ '+costText(plan.estimate,item.rate):'Цена неизвестна'}</small>}
                {!plan.missing_key && <RateEditor {...item}/>}
              </>}
            </div>;
          })}
          {models.length<4 && !!available.length && <label className="compare-add"><Plus size={16}/>
            <select value="" aria-label="Добавить модель" onChange={e=>setModels([...models,e.target.value])}>
              <option value="" disabled>Добавить модель</option>
              {available.map(model=><option key={model} value={model}>{model}</option>)}
            </select></label>}
          {workspace.models.length<2 && <small>Добавьте ещё одну модель чата в настройках подключений.</small>}
          {reason ? <small>{reason}</small> : !current && <small role="status">Оцениваю запросы…</small>}
          {current?.error && <div role="alert" className="trial-warning">{current.error}
            <button className="studio-link" onClick={()=>refresh(x=>x+1)}>Обновить</button></div>}
          {quote && <>
            <Summary rows={rows}/>
            {quote.monthly_remaining!=null && <small>Осталось на месяц · {count(quote.monthly_remaining)} токенов</small>}
            {quote.over_budget || real?.estimate.output_tokens===0 ?
              <small role="alert" className="trial-warning">Недостаточно токенов. Уменьшите лимит ответа или проверьте бюджет.</small> :
              real && real.estimate.output_tokens<task.max_output && <small>Бюджет ограничил ответ каждой модели до {count(real.estimate.output_tokens)} токенов.</small>}
          </>}
          <small>Каждая выбранная модель получит задание, инструкции и описания инструментов. Один шаг без выполнения действий. Возможна оплата.</small>
        </div>
      </div> : <>
        <div className="studio-row compare-summary" role="status">
          <h3>{running?'Жду ответы':'Готово'} · {successes.length} из {models.length}</h3>
          {!!successes.length && <Summary rows={successes}/>}
        </div>
        <details className="compare-review"><summary>Задание и проверки<ChevronDown size={15}/></summary>
          <p>{task.message}</p><Checks criteria={criteria} change={setCriteria} quote={results.quote}/>
        </details>
        <div className="compare-grid" data-count={models.length}>
          {results.rows.map(row=>{
            const model=row.plan.model;
            return <Answer key={model} row={row} criteria={criteria} running={running} leaders={leaders}
              selected={model===draft.model} stop={()=>stop(model)} onChange={patch=>update(model,patch)} onChoose={()=>dismiss(model)}/>;
          })}
        </div>
        <small>Итоги по полученным ответам. Время измерено на сервере. Цены ориентировочные. Выбор модели изменит только черновик.</small>
      </>}
    </div>
    {editing ? <div className="compare-foot">
      {results?.body===body && <button className="studio-link" onClick={toggle}>К ответам</button>}
      <button className="button primary" disabled={blocked} onClick={start}><Play size={15}/>Запустить сравнение</button>
    </div> : !running && <div className="compare-foot">
      <button className="button secondary" onClick={toggle}><Pencil size={14}/>Изменить условия</button>
    </div>}
  </dialog>,document.body);
}
