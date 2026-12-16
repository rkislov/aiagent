import React from 'react';
import {Bot, UsersRound, X} from 'lucide-react';

export default function Subagents({draft, agents, change}) {
  const selected = draft.subagents || {};
  const names = Object.keys(selected);
  const available = agents.filter(a=>a.name!==draft.name && !names.includes(a.name));
  const update = (name, value) => {
    const next = {...selected};
    if (value===null) delete next[name];
    else next[name]=value;
    change({subagents:next});
  };
  return <section className="studio-helpers">
    <div className="studio-row"><h2><UsersRound size={18}/>Помощники</h2><small>{names.length} из 4</small></div>
    <small>Основной агент распределит задачи и соберёт ответ. Перед запуском вы увидите поручения и файлы.</small>
    {names.length<4 && <select aria-label="Добавить помощника" value="" disabled={!available.length}
      onChange={event=>update(event.target.value,'')}>
      <option value="" disabled>{available.length?'Выберите агента…':'Нет доступных помощников'}</option>
      {available.map(a=><option key={a.name} value={a.name}>{a.title||a.name}</option>)}
    </select>}
    {names.map(name=>{
      const agent=agents.find(a=>a.name===name);
      const sameProvider=agent && !name.startsWith('shared_') && agent.model.split(':')[0]===draft.model.split(':')[0];
      return <div key={name} className="studio-item">
        <span><Bot size={16}/><strong>{agent?.title||name}</strong>
          <button type="button" aria-label={'Убрать помощника '+name} onClick={()=>update(name,null)}><X size={16}/></button>
        </span>
        <small>{!agent?'Помощник недоступен':sameProvider?agent.model:'Модель основного агента · '+draft.model}</small>
        <label>Когда поручать работу<textarea rows={2} maxLength={500} required value={selected[name]}
          placeholder="Например, сверить цены и сроки в приложениях"
          onChange={event=>update(name,event.target.value)}/></label>
      </div>;
    })}
    {!!names.length&&<small>Только переданные материалы. Без истории, инструментов и дальнейшего делегирования.</small>}
  </section>;
}
