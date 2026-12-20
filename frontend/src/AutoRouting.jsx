import React, {useState} from 'react';
import {ArrowRightLeft, Brain, ChevronDown, Gauge, Layers, Scale, ShieldCheck, Sparkles, Wallet} from 'lucide-react';
import {routeEffort, routeSwitches} from './route-status';
import {supportsRouteEffort} from './reasoning';

const modes = {
  balanced: ['Баланс', Scale, 'Учитывать сложность задачи, тариф и время ответа.'],
  quality: ['Качество', Layers, 'Предпочитать модели для сложных задач. Ответ может стоить дороже.'],
  speed: ['Скорость', Gauge, 'Сначала сравнить время ответа по замерам или настройкам модели.'],
  cost: ['Экономия', Wallet, 'Выбрать минимальную оценку стоимости среди известных тарифов.'],
};
export const priorities = Object.fromEntries(Object.entries(modes).map(([id,[label]])=>[id,label]));
const difficulty = {simple:'Простая', standard:'Обычная', complex:'Сложная'};
const tier = {light:'Базовый', standard:'Стандартный', advanced:'Продвинутый'};

export function RouteLabel({policy, switchedTo}) {
  const Icon = policy.trusted_only ? ShieldCheck : switchedTo ? ArrowRightLeft : Sparkles;
  return <><Icon size={15}/><span>{switchedTo || <>Авто<span className="route-mode-name"> · {modes[policy.priority][0]}</span></>}</span></>;
}

export function FailoverOption({checked, onChange, busy}) {
  return <label className="route-failover">
    <input type="checkbox" checked={checked} disabled={busy} onChange={event=>onChange(event.target.checked)}/>
    Менять модель при сбое или таймауте
  </label>;
}

export function RouteOptions({policy, setPolicy, candidates, reasoning, privateMode, busy}) {
  const [expanded, setExpanded] = useState(false);
  const allowed = candidates.filter(m => !policy.trusted_only || m.trusted);
  const options = allowed.filter(m=>supportsRouteEffort(m,reasoning));
  const count = options.length;
  return <div className="route-options">
    <div className="route-cap"><Sparkles size={15}/>Приоритет
      <button type="button" aria-expanded={expanded && !!count} disabled={!count} onClick={() => setExpanded(!expanded)}>
        Доступно моделей · {count}<ChevronDown size={13}/>
      </button>
    </div>
    {count<allowed.length&&<small>Показаны модели с выбранным уровнем рассуждения.</small>}
    {expanded && count>0 && <ul className="route-list" tabIndex={0} aria-label="Модели для автовыбора">
      {options.map(m=><li key={m.model}><span>{m.model}</span>
        {m.trusted && <small><ShieldCheck size={14}/>Доверенная</small>}
      </li>)}
    </ul>}
    <div role="group" aria-label="Приоритет автовыбора" className="route-modes">
      {Object.entries(modes).map(([id, [title, Icon]]) =>
        <button type="button" key={id} disabled={busy} aria-pressed={id === policy.priority}
          onClick={() => setPolicy({...policy, priority:id})}><Icon size={15}/>{title}</button>)}
    </div>
    <small>{modes[policy.priority][2]}</small>
    <label className="route-trust">
      <input type="checkbox" checked={policy.trusted_only} disabled={busy || privateMode}
        onChange={event => setPolicy({...policy, trusted_only:event.target.checked})}/>
      Только доверенные модели
    </label>
    <FailoverOption checked={policy.failover!==false} busy={busy}
      onChange={failover=>setPolicy({...policy, failover})}/>
    <small>
      {privateMode ? 'После обезличивания доступны только доверенные модели. ' :
        policy.trusted_only && 'Фильтр касается модели ответа. У инструментов свои сервисы. Для обезличивания включите «Приватно». '}
      {policy.failover===false ? 'Если модель недоступна, запрос остановится.' :
        count<=1 ? (count ? 'Нет запасной модели с такими настройками.' : '') :
        'До начала ответа и вызова инструментов возможно до двух замен. Каждая попытка может быть платной.'}
    </small>
    {!count && <small role="alert">Нет подходящих моделей. Проверьте автовыбор в разделе «Подключения → Модели».</small>}
  </div>;
}

function price(value) {
  if (value == null) return 'Нет тарифа';
  if (value > 0 && value < 0.000001) return '< 0,000001 $';
  return value.toLocaleString('ru-RU', {maximumFractionDigits:6}) + ' $';
}

export function RouteReceipt({route}) {
  const manual = route?.priority==='manual';
  if (!route || typeof route.model !== 'string' || (!manual && !Object.hasOwn(modes, route.priority))) return null;
  const effort = routeEffort(route);
  const effortHint = effort ? ' · Рассуждение · '+effort.label : '';
  const changes = routeSwitches(route);
  const switchHint = changes.length ? ' · Переключений модели · '+changes.length : '';
  const duration = route.latency_ms == null ? 'Нет данных' : route.latency_ms < 1000
    ? route.latency_ms + ' мс' : (route.latency_ms / 1000).toLocaleString('ru-RU', {maximumFractionDigits:2}) + ' с';
  return <details className="route-receipt" onToggle={event=>{
    const receipt = event.currentTarget;
    if (!receipt.open) return;
    const message = receipt.closest('.assistant-message');
    const viewport = receipt.closest('.chat-scroll');
    const fits = message && viewport && message.offsetHeight + 20 < viewport.clientHeight;
    (fits ? message : receipt).scrollIntoView({block:'nearest'});
  }}>
    <summary aria-label={'Почему · Модель ответа · '+route.model+effortHint+switchHint} title={route.model+effortHint+switchHint}>
      {route.trusted ? <ShieldCheck size={13} aria-label="Доверенная модель"/> : <Sparkles size={13}/>}
      <span className="route-model">{!manual&&'Авто · '}{route.model}</span>
      {effort&&<span className="route-effort"><Brain size={14} aria-hidden="true"/>{manual&&'Авто · '}{effort.label}</span>}
      {changes.length>0&&<b className="route-switch-count"><ArrowRightLeft size={12}/>{changes.length}</b>}
      <span className="route-why">Почему?</span>
      <ChevronDown size={13}/>
    </summary>
    <div className="route-info">
      <strong>Модель ответа · {route.model}{!manual&&' · '+modes[route.priority][0]}</strong>
      <p>{route.reason}</p>
      {changes.length>0&&<ol className="route-switches" aria-label="Переключения модели">
        {changes.map(({from,to,reason},index)=><li key={index}>
          <ArrowRightLeft size={14} aria-hidden="true"/>
          <span>{from} → {to}</span><small>{reason}</small>
        </li>)}
      </ol>}
      {route.task_reason&&<p><b>{difficulty[route.complexity]} задача.</b> {route.task_reason}</p>}
      {effort&&<div className="route-decision">
        <strong>Рассуждение · {effort.label}{effort.mode&&' · '+effort.mode}</strong>
        <p>{route.effort_reason}</p>
      </div>}
      {!manual&&<>
      <dl>
        {!route.task_reason&&<div><dt>Задача</dt><dd>{difficulty[route.complexity]}</dd></div>}
        <div><dt>Класс модели</dt><dd>{tier[route.quality]}</dd></div>
        <div><dt>Оценка вызова</dt><dd>{price(route.cost_usd)}</dd></div>
        <div><dt>{route.samples ? 'Медиана' : 'Время ответа'}</dt><dd>{duration}</dd></div>
      </dl>
      <small>{route.trusted_only && 'Только доверенные. '}Подошло моделей · {route.candidate_count}.
        {route.failover===false ? ' Переключение отключено.' :
          !changes.length && Number.isInteger(route.fallback_count) && ' Запасных моделей · '+route.fallback_count+'.'}
        {route.cost_usd != null && (changes.length ? ' Оценка последнего вызова на ' : ' Оценка за один вызов на ') + route.input_tokens + ' входных и ' + route.output_tokens + ' выходных токенов.'}
        {route.samples ? ' Замеров за 30 дней · ' + route.samples + '.' : route.latency_source === 'manual' && ' Время задано в настройках.'}</small>
      </>}
    </div>
  </details>;
}
