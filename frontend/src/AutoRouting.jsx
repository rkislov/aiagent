import React, {useState} from 'react';
import {ChevronDown, Gauge, Layers, Scale, ShieldCheck, Sparkles, Wallet} from 'lucide-react';

const modes = {
  balanced: ['Баланс', Scale, 'Учитывать сложность задачи, тариф и время ответа.'],
  quality: ['Качество', Layers, 'Предпочитать модели для сложных задач. Ответ может стоить дороже.'],
  speed: ['Скорость', Gauge, 'Сначала сравнить время ответа по замерам или настройкам модели.'],
  cost: ['Экономия', Wallet, 'Выбрать минимальную оценку стоимости среди известных тарифов.'],
};
export const priorities = Object.fromEntries(Object.entries(modes).map(([id,[label]])=>[id,label]));
const difficulty = {simple:'Простая', standard:'Обычная', complex:'Сложная'};
const tier = {light:'Базовый', standard:'Стандартный', advanced:'Продвинутый'};

export function RouteLabel({policy}) {
  const Icon = policy.trusted_only ? ShieldCheck : Sparkles;
  return <><Icon size={15}/><span>Авто<span className="route-mode-name"> · {modes[policy.priority][0]}</span></span></>;
}

export function RouteOptions({policy, setPolicy, candidates, privateMode, busy}) {
  const [expanded, setExpanded] = useState(false);
  const options = candidates.filter(m => !policy.trusted_only || m.trusted);
  const count = options.length;
  return <div className="route-options">
    <div className="route-cap"><Sparkles size={15}/>Приоритет
      <button type="button" aria-expanded={expanded && !!count} disabled={!count} onClick={() => setExpanded(!expanded)}>
        Доступно моделей · {count}<ChevronDown size={13}/>
      </button>
    </div>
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
    <small>{privateMode ? 'После обезличивания запрос получит только доверенная модель.' :
      policy.trusted_only ? 'Фильтр действует на модель ответа. Для обезличивания включите «Приватно». Подключённые инструменты используют свои сервисы.' :
      'Модель ответа выбирается для каждого сообщения. Подходящую модель и причину выбора вы увидите в чате.'}</small>
    {!count && <small role="alert">Нет подходящих моделей. Проверьте автовыбор в разделе «Подключения → Модели».</small>}
  </div>;
}

function price(value) {
  if (value == null) return 'Нет тарифа';
  if (value > 0 && value < 0.000001) return '< 0,000001 $';
  return value.toLocaleString('ru-RU', {maximumFractionDigits:6}) + ' $';
}

export function RouteReceipt({route}) {
  if (!route || typeof route.model !== 'string' || !Object.hasOwn(modes, route.priority)) return null;
  const duration = route.latency_ms == null ? 'Нет данных' : route.latency_ms < 1000
    ? route.latency_ms + ' мс' : (route.latency_ms / 1000).toLocaleString('ru-RU', {maximumFractionDigits:2}) + ' с';
  return <details className="route-receipt" onToggle={event=>{
    if (event.currentTarget.open) event.currentTarget.scrollIntoView({block:'nearest'});
  }}>
    <summary aria-label={'Почему выбрана модель ' + route.model} title={'Почему эта модель · ' + route.model}>
      {route.trusted ? <ShieldCheck size={13} aria-label="Доверенная модель"/> : <Sparkles size={13}/>}
      <span>Авто · {route.model}</span><ChevronDown size={13}/>
    </summary>
    <div className="route-info">
      <strong>{modes[route.priority][0]} · {route.model}</strong>
      <p>{route.reason}</p>
      <dl>
        <div><dt>Задача</dt><dd>{difficulty[route.complexity]}</dd></div>
        <div><dt>Уровень модели</dt><dd>{tier[route.quality]}</dd></div>
        <div><dt>Оценка вызова</dt><dd>{price(route.cost_usd)}</dd></div>
        <div><dt>{route.samples ? 'Медиана' : 'Время ответа'}</dt><dd>{duration}</dd></div>
      </dl>
      <small>{route.trusted_only && 'Только доверенные. '}Подошло моделей · {route.candidate_count}.
        {route.cost_usd != null && ' Оценка за один вызов на ' + route.input_tokens + ' входных и ' + route.output_tokens + ' выходных токенов.'}
        {route.samples ? ' Замеров за 30 дней · ' + route.samples + '.' : route.latency_source === 'manual' && ' Время задано в настройках.'}</small>
    </div>
  </details>;
}
