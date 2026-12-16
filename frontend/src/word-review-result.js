// Only project summary data into the chat. The raw Word patch contains
// replacement text and offsets intended for the add-in, not the result card.
export function wordReviewResult({status, output = {}, word_review: review}) {
  if (status === 'running') return {title:'Сохраняю копию…'};
  if (status === 'cancelled' || output.cancelled) return {title:'Рецензирование остановлено'};
  // Saved conversations only carry the tool output, so a historical denial
  // can come back as an error without its original status.
  if (status === 'denied' || output.error === 'Action denied: explicit confirmation was not received') {
    return {title:'Копия не создана', note:'Подтверждение на сохранение не получено.'};
  }

  const saved = status === 'ok' && !!output.file;
  const issues = new Map((output.issues || []).map(item=>[item.number,item.reason]));
  const unchanged = new Set(output.unchanged_edits || []);
  for (const check of review?.checks || []) {
    if (check.status === 'invalid' && !issues.has(check.number)) issues.set(check.number,check.reason);
    if (check.status === 'unchanged') unchanged.add(check.number);
  }
  for (const number of output.skipped_edits || []) {
    if (!issues.has(number)) issues.set(number,'Причина не указана в истории.');
  }

  if (output.repair_requested) return {title:'Правки возвращены агенту',note:'Копия пока не создана.'};
  if (!saved && !issues.size && !unchanged.size) {
    return {title:'Копия не создана',note:typeof output.error === 'string' ? output.error : 'Не удалось сохранить исправления Word.'};
  }
  const count = saved ? output.saved_edits ?? output.word_patch?.length : 0;
  const total = count + issues.size + unchanged.size;
  const title = saved
    ? output.auto_approved ? 'Копия сохранена автоматически' : 'Копия сохранена'
    : 'Копия не создана';
  return {
    title,
    count:count == null ? null : `Внесено ${count} из ${total}`,
    skipped:[...issues].map(([number,reason])=>({number,reason})),
    unchanged:[...unchanged],
  };
}
