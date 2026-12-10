import React from 'react';
import {Bot, Check, FileSearch, Files, Loader2, MinusCircle, XCircle} from 'lucide-react';

const roles = {
  contract: {label: 'Проверка договора', Icon: FileSearch},
  annexes: {label: 'Сверка приложений', Icon: Files},
  coordinator: {label: 'Основной агент', Icon: Bot},
};
const stages = {
  queued: 'Ожидает запуска',
  approval: 'Ждёт подтверждения',
  reading: 'Читает документы',
  collecting: 'Ждёт выводы специалистов',
  synthesizing: 'Собирает итог',
  done: 'Готово',
  partial: 'Проверено частично',
  error: 'Ошибка',
  cancelled: 'Остановлено',
};
const activeStages = new Set(['reading', 'collecting', 'reviewing', 'synthesizing']);
const terminal = new Set(['done', 'partial', 'error', 'cancelled']);

export function stopTeamSteps(members) {
  return members?.map(member => terminal.has(member.stage) ? member : {...member, stage: 'cancelled', detail: null});
}

export default function ContractTeam({members, displayAgent}) {
  if (!members?.length) return null;
  return <section className="contract-team floating-tile rounded-2xl p-3 mt-2" aria-label="Этапы команды">
    <ul className="list-none m-0 p-0 grid gap-2" aria-live="polite">
      {members.map(member => {
        const {label, Icon} = roles[member.role];
        const stage = member.stage === 'reviewing'
          ? member.role === 'contract' ? 'Проверяет условия' : 'Сверяет приложения' : stages[member.stage];
        const Status = activeStages.has(member.stage) ? Loader2 : member.stage === 'done' ? Check :
          member.stage === 'error' ? XCircle : member.stage === 'cancelled' || member.stage === 'partial' ? MinusCircle : null;
        return <li key={member.role} className="contract-team-row flex flex-wrap items-start gap-2 text-sm" data-stage={member.stage}>
          <Icon size={17} aria-hidden="true"/>
          <div className="flex-1 min-w-0">
            <strong>{label}</strong>
            {member.agent && <small className="muted block">{displayAgent(member.agent)}</small>}
            {member.detail && <small className="muted block mt-1 break-words">{member.detail}</small>}
          </div>
          <span className="contract-team-status flex items-center gap-1">
            {Status && <Status size={14} className={activeStages.has(member.stage) ? 'spin' : ''} aria-hidden="true"/>}{stage}
          </span>
        </li>;
      })}
    </ul>
  </section>;
}
