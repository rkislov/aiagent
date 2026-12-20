import React, {useId} from 'react';
import {createPortal} from 'react-dom';
import {ArrowRight, Brain, Check, ChevronDown, CircleOff, LockKeyhole, Settings2, Sparkles} from 'lucide-react';
import {useComposerMenu} from './useComposerMenu';

const labels = {
  unavailable: ['Уровень не настраивается', '—'],
  default: ['По умолчанию', 'Станд.'],
  auto: ['Авто', 'Авто'],
  none: ['Выключено', 'Выкл'],
  minimal: ['Минимальный', 'Мин.'],
  low: ['Низкий', 'Низк.'],
  medium: ['Средний', 'Сред.'],
  high: ['Высокий', 'Выс.'],
  xhigh: ['Очень высокий', 'Оч. выс.'],
  max: ['Максимальный', 'Макс.'],
};

function Indicator({option, levels}) {
  const Icon = {auto:Sparkles, default:Settings2, none:CircleOff}[option];
  if (Icon) return <Icon size={16} aria-hidden="true"/>;
  if (levels.length===1) return <Brain size={16} aria-hidden="true"/>;
  return <span aria-hidden="true" className="effort-scale">
    {levels.map((level,index)=><b key={level} data-on={index<=levels.indexOf(option)}/>)}
  </span>;
}

export default function ReasoningMenu({control, disabled, onChange, onSettings}) {
  const {key, value, options, alternatives=[], changeModel, pinned} = control;
  const {visible, close, target, triggerProps, menuProps} = useComposerMenu(disabled, false, undefined, key);
  const levels = options.filter(item=>!['auto','default','none'].includes(item));
  const binary = levels.length===1 && levels[0]==='medium' && options.includes('none');
  const label = item => binary && item==='medium' ? ['Включено','Вкл'] : labels[item];
  const modelName = ref => ref.slice(ref.indexOf(':')+1);
  const id = useId();
  return <>
    <button {...triggerProps} className={'composer-tool thinking-toggle'+(levels.includes(value)?' active':'')}
      aria-label="Рассуждение" aria-describedby={id} title={'Рассуждение · '+label(value)[0]}>
      <Brain size={17} aria-hidden="true"/><span>Рассуждение</span>
      <small id={id} aria-label={label(value)[0]}>{value==='medium' && !options.length ? 'Средний' : label(value)[1]}</small><ChevronDown size={13} aria-hidden="true"/>
    </button>
    {visible && createPortal(
      <div {...menuProps} className="composer-tools-menu reasoning-menu" aria-label="Рассуждение">
        <div className="effort-title">{binary?'Рассуждение':'Уровень рассуждения'}</div>
        {!options.length && <>
          <div className="effort-fixed"><LockKeyhole size={15} aria-hidden="true"/>{label(value)[0]}</div>
          <div className="effort-note">
            {key==='auto' ? 'У доступных моделей нет выбора уровня.'
              : value==='unavailable' ? `Модель ${modelName(key)} не поддерживает выбор уровня.`
              : `У ${modelName(key)} этот уровень фиксирован.`}
            {pinned && ' Модель задана в настройках агента.'}
            {!changeModel && !onSettings && ' Сменить модель можно в новом временном чате.'}
          </div>
          <div role="separator"/>
          {alternatives.length ? <>
            <div className="effort-title">Сменить модель для настройки</div>
            {alternatives.map(ref=><button type="button" key={ref} role="menuitem" tabIndex={-1}
              aria-label={'Перейти на '+ref} onClick={()=>{onChange(null);changeModel(ref);}}>
              <Sparkles size={16} aria-hidden="true"/><span>{modelName(ref)}</span><ArrowRight size={14} aria-hidden="true"/>
            </button>)}
          </> : <button type="button" role="menuitem" tabIndex={-1} onClick={()=>{close();onSettings?.();}}>
            {onSettings ? <Settings2 size={16} aria-hidden="true"/> : <Check size={16} aria-hidden="true"/>}
            <span>{onSettings?'Настройки диалога':'Понятно'}</span>
          </button>}
        </>}
        {options.map(option=><button type="button" key={option} role="menuitemradio" aria-checked={value===option}
          tabIndex={-1} onClick={()=>{close();onChange({model:key,value:option});}}>
          <Indicator option={option} levels={levels}/>
          <span>{label(option)[0]}{option==='auto'&&<small>По сложности задачи</small>}</span>
          {value===option&&<Check size={16} aria-hidden="true"/>}
        </button>)}
      </div>, target)}
  </>;
}
