import React, {useState} from 'react';
import {ChevronDown, RotateCcw, Route, ShieldCheck} from 'lucide-react';
import {keylessEndpoint, parseRule, routingModels} from './auto-model-settings.js';

export default function AutoModelSettings({entry, models: chatModels, onChange}) {
  const [selected, setSelected] = useState('');
  const models = routingModels(chatModels);
  if (entry.type === 'demo' || !models.length) return null;
  const routing = entry.routing || {};
  const id = models.includes(selected) ? selected : models[0];
  const keyless = keylessEndpoint(entry);
  const configured = model => Object.prototype.hasOwnProperty.call(routing, model);
  const included = model => configured(model) ? routing[model].enabled !== false : !keyless;
  const custom = configured(id);
  const rule = custom ? routing[id] : {};
  const enabled = included(id);
  const count = models.filter(included).length;
  const {error} = parseRule(rule);

  function set(key, value) {
    onChange({...routing, [id]: {...rule, [key]: value}});
  }
  function reset() {
    const next = {...routing};
    delete next[id];
    onChange(next);
  }
  return <details className="auto-model-settings">
    <summary>
      <Route size={16}/>Автовыбор модели
      <span>{count} из {models.length}</span><ChevronDown size={16}/>
    </summary>
    <div className="auto-model-fields">
      <label>Модель
        <select value={id} onChange={event => setSelected(event.target.value)}>
          {models.map(model => <option value={model} key={model}>
            {model}{!included(model) ? ' · исключена' : routing[model]?.trusted ? ' · доверенная' : ''}
          </option>)}
        </select>
      </label>
      <div className="auto-model-actions">
        <label className="checkbox-label">
          <input type="checkbox" checked={enabled} onChange={event => set('enabled', event.target.checked)}/>
          Включить в автовыбор
        </label>
        {custom && <button type="button" onClick={reset} title="Сбросить настройки этой модели">
          <RotateCcw size={13}/>Сбросить
        </button>}
      </div>
      {keyless && <small>Без API-ключа автовыбор использует только отмеченные вами модели этого сервера.</small>}
      {enabled || error ? <>
        <div className="auto-model-grid">
          <label>Уровень задач
            <select value={rule.quality || 'auto'} onChange={event => set('quality', event.target.value)}>
              <option value="auto">Авто</option>
              <option value="light">Простые</option>
              <option value="standard">Обычные</option>
              <option value="advanced">Сложные</option>
            </select>
          </label>
          <label>Анализ изображений
            <select value={rule.vision == null ? 'auto' : String(rule.vision)}
              onChange={event => set('vision', event.target.value === 'auto' ? null : event.target.value === 'true')}>
              <option value="auto">Авто</option>
              <option value="true">Да</option>
              <option value="false">Нет</option>
            </select>
          </label>
          <label>Время ответа, мс
            <input inputMode="numeric" placeholder="По истории" value={rule.speed_ms ?? ''}
              onChange={event => set('speed_ms', event.target.value)}/>
          </label>
        </div>
        <small>Укажите время ответа для первых запросов. Затем автовыбор учтёт реальные замеры.</small>
        <div className="auto-model-grid">
          <label>Вход, $ за 1 млн токенов
            <input inputMode="decimal" placeholder="Авто" value={rule.input_usd ?? ''}
              onChange={event => set('input_usd', event.target.value)}/>
          </label>
          <label>Выход, $ за 1 млн токенов
            <input inputMode="decimal" placeholder="Авто" value={rule.output_usd ?? ''}
              onChange={event => set('output_usd', event.target.value)}/>
          </label>
        </div>
        <label className="checkbox-label auto-model-trust">
          <input type="checkbox" checked={!!rule.trusted} onChange={event => set('trusted', event.target.checked)}/>
          <ShieldCheck size={16}/>Разрешить конфиденциальные запросы
        </label>
        <small>Доверяйте только проверенному серверу. Он сможет получать конфиденциальные данные для ответа. Обезличивание настраивается отдельно в разделе «Для приватных процессов».</small>
      </> : <small>Модель останется доступной для ручного выбора.</small>}
      {error && <small role="alert">{error}</small>}
    </div>
  </details>;
}
