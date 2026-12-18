import React from 'react';
import {Presentation, X} from 'lucide-react';
import {profiles} from './presentation-profiles.js';

export default function PresentationProfile({value, choose, disabled}) {
 const active=value!=='auto';
 const hint=profiles.find(item=>item.id===value)?.description||
   'Выберите сценарий для создания презентации. «Авто» оставляет запрос без изменений.';
 return <div className="presentation-profile" data-active={active}>
  <label title={hint}>
   <Presentation size={16} aria-hidden="true"/>
   <span>{active?'Создать PPTX':'Сценарий PPTX'}</span>
   <select aria-label="Сценарий создания презентации PPTX" aria-description={hint} value={value}
     disabled={disabled} onChange={event=>choose(event.target.value)}>
    <option value="auto">Авто</option>
    <optgroup label="Создать презентацию">
     {profiles.map(({id,label,description})=><option key={id} value={id} title={description}>{label}</option>)}
    </optgroup>
   </select>
  </label>
  {active&&<button type="button" disabled={disabled} onClick={()=>choose('auto')}
    aria-label="Сбросить сценарий PPTX" title="Вернуться к автоматическому выбору"><X size={14}/></button>}
 </div>;
}
