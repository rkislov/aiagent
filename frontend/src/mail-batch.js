// Only these readers understand the IMAP query and batch parameters.
export const mailSources = {
  imap_read:'IMAP', gmail_read:'Gmail', mailru_mail_read:'Mail.ru', yandex_mail_read:'Яндекс Почта',
};

export const isMailReader = skill => Object.hasOwn(mailSources,skill);
export const isMailProgress = phase => phase==='mail_batch' || phase==='mail_summary';

export function mailApproval(values) {
  const all=values.limit===0||values.limit==='Все письма за период';
  return {
    ...values,
    ...(values.query==='ALL' ? {query:all?'Все письма':'Последние письма'} : {}),
    ...(values.limit===0 ? {limit:'Все письма за период'} : {}),
  };
}

const number = new Intl.NumberFormat('ru-RU');
const count = n => Number.isSafeInteger(n)&&n>=0 ? number.format(n) : '—';

// Keep the total search hits distinct from the requested subset. A read attempt
// is not proof that the message contributed to the model's final report.
export function mailCoverage({total,selected,scanned,failed,shortened,reviewed,partial}) {
  const incomplete=!!partial||failed>0||reviewed<selected;
  const warning=incomplete?'Неполный анализ':shortened>0?'Есть сокращённые письма':'';
  return {
    title:total===0?'Писем не найдено':`Разобрано ${count(reviewed)} из ${count(selected)}`,
    warning,
    counts:[
      ['Найдено',count(total)], ['Выбрано',count(selected)], ['Попыток чтения',count(scanned)],
      ['Разобрано',count(reviewed)], ['Ошибок чтения',count(failed)], ['Сокращено',count(shortened)],
    ],
  };
}
