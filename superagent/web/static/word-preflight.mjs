export const reviewGroups = [
  {status: 'invalid', title: 'Требуют исправления'},
  {status: 'ready', title: 'Готовы'},
  {status: 'unchanged', title: 'Без изменений'},
];

export function wordReviewGroups({checks}) {
  return reviewGroups.map(group => ({...group, checks: checks.filter(check => check.status === group.status)}));
}

export function wordApprovalLabel({checks}) {
  const ready = checks.filter(check => check.status === 'ready').length;
  return checks.some(check => check.status === 'invalid')
    ? `Сохранить готовые (${ready}), остальные пропустить`
    : `Сохранить DOCX с правками (${ready})`;
}
