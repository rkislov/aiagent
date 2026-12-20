import React, {useId} from 'react';
import {createPortal} from 'react-dom';
import {Brain, Check, ChevronDown, CircleOff, Settings2, Sparkles} from 'lucide-react';
import {useComposerMenu} from './useComposerMenu';

const labels = {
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

export default function ReasoningMenu({control, disabled, onChange}) {
  const {visible, close, target, triggerProps, menuProps} = useComposerMenu(disabled);
  const {key, value, options} = control;
  const levels = options.filter(item=>!['auto','default','none'].includes(item));
  const binary = levels.length===1 && levels[0]==='medium' && options.includes('none');
  const label = item => binary && item==='medium' ? ['Включено','Вкл'] : labels[item];
  const id = useId();
  return <>
    <button {...triggerProps} className={'composer-tool thinking-toggle'+(levels.includes(value)?' active':'')}
      aria-label="Рассуждение" aria-describedby={id} title={'Рассуждение · '+label(value)[0]}>
      <Brain size={17} aria-hidden="true"/><span>Рассуждение</span>
      <small id={id} aria-label={label(value)[0]}>{label(value)[1]}</small><ChevronDown size={13} aria-hidden="true"/>
    </button>
    {visible && createPortal(
      <div {...menuProps} className="composer-tools-menu reasoning-menu" aria-label="Рассуждение">
        <div className="effort-title">{binary?'Рассуждение':'Уровень рассуждения'}</div>
        {options.map(option=><button type="button" key={option} role="menuitemradio" aria-checked={value===option}
          tabIndex={-1} onClick={()=>{close();onChange({model:key,value:option});}}>
          <Indicator option={option} levels={levels}/>
          <span>{label(option)[0]}{option==='auto'&&<small>По сложности задачи</small>}</span>
          {value===option&&<Check size={16} aria-hidden="true"/>}
        </button>)}
      </div>, target)}
  </>;
}
