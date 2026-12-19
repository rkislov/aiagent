import React from 'react';
import {CalendarCheck, FilePenLine} from 'lucide-react';
import {exchangeDate} from './exchange-tools';

export default function ExchangeResult({output}) {
  const event = output.kind === 'event';
  const Icon = event ? CalendarCheck : FilePenLine;
  return <div className="exchange-result">
    <Icon size={18} aria-hidden="true"/>
    <div>
      <strong>{output.subject}</strong>
      <div>{event ? 'Событие добавлено в календарь Exchange' : 'Черновик сохранён в Exchange'}
        {event && output.invitations_sent === false && ' · Без приглашений'}
        {!event && output.sent === false && ' · Письмо не отправлено'}</div>
      {event && <div>{exchangeDate(output.start)} — {exchangeDate(output.end)}</div>}
    </div>
  </div>;
}
