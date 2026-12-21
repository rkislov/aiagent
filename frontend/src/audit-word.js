const stages = {
  started: 'Запрос принят браузером',
  ready: 'Документ готов',
  no_edits: 'Нет предложенных правок, копия не создана',
  all_skipped: 'Все правки пропущены, копия не создана',
  cancelled: 'Формирование отменено',
  input_error: 'Ошибка подготовки или обезличивания',
  analysis_error: 'Не удалось получить список правок',
  restore_error: 'Ошибка восстановления данных',
  build_error: 'Не удалось собрать DOCX',
  download_started: 'Скачивание запущено',
  saved: 'Файл сохранён',
  download_cancelled: 'Сохранение отменено',
  download_error: 'Ошибка сохранения',
};

export function wordEvent(row) {
  const data = row.word ?? row.output;
  if (!data || !Object.hasOwn(stages,data.stage)) return {label:'Приватный Word'};
  const type = data.document === 'review' ? 'Правки' : 'Сводка';
  const ref = typeof data.ref === 'string' && /^[a-f0-9]{12}$/.test(data.ref) ? ' · № ' + data.ref : '';
  const counts = Number.isSafeInteger(data.applied) && Number.isSafeInteger(data.skipped)
    ? ' · Внесено ' + data.applied + ' · Пропущено ' + data.skipped : '';
  return {label:type + ' · ' + stages[data.stage] + counts, ref,
    phase:data.stage === 'started' ? 'Начато' : data.stage === 'download_started' ? 'Запущено' : ''};
}
